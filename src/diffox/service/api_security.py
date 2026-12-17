"""An account's security checks through the API (2026-12-08, the fifth slice's first part), under
`/installations/{installation_id}`: `GET …/security`, `GET …/security/problems/{problem_id}` and
`GET …/repositories/{repository_id}/scan-report`, which read; and what a reader does there, which writes: `POST
…/repositories/{repository_id}/rule-checks`, `POST …/repositories/{repository_id}/code-scans`, and `PUT` and `DELETE
…/repositories/{repository_id}/code-findings/{fingerprint}/closure`.

EVERY ROLE DOES WHAT TODAY'S CONSOLE LETS A READER DO (a member starts a code scan on the
account's own key, as today), AND EACH WRITE ASKS GITHUB FIRST (`api_accounts.role_now`): the person may still read the
account, and the repository is one GitHub shows them that the scan switch names, and for a code scan or an issue the code
switch too. What is written is `scan_writes`', which today's console's doors call as well, so both leave the same rows.

EVERY READER, AN OWNER TOO, READS THE REPOSITORIES GITHUB SHOWS THEM, as today's Güvenlik does (`console._security_read`
over `diary_access.visible_repositories`): the checks are of the repositories that stand today, which the reader's own
token lists, among the ones the scan switch names, in an account that is on. A list GitHub could not give is said
(`scope.state: "unreadable"`, no rows), never read as none; a problem of a repository outside the reader's list answers
`404`, the answer one that does not exist gets.

WHAT IS ANSWERED IS TODAY'S PAGE'S, BY ITS OWN READS AND DECISIONS: the problems are `console_scan.problems`, open as the
page and the report call them; each figure is `console_scan.rule_figure` or `code_figure`, each repository's cell
`code_cell` or `rule_cells`, the decisions the page words — so a figure counts what the list beneath it lists, and "none
found" and "never checked" are never one number. A problem's name is today's (`console_scan.problem_key`), so both
consoles address one problem alike. A rule kind's title and remedy are a code and its facts for the console to word; a
code finding's are the model's own text, in the language it wrote them in.

A SECRET'S VALUE IS IN NO ANSWER: what a check stores is masked when it is read (`security.secrets`), and only that is
answered. Nothing is said of what a scan cost.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import re
from typing import Any, Callable, ContextManager, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from diffox.service import (code_scan_store, console, console_scan, diary_access, github, language, records, scan_store,
                            scan_writes)
from diffox.service.api import Problem
from diffox.service.api_accounts import account_of, role_now
from diffox.service.api_auth import GITHUB_RETRY_S, _instant, authenticated, json_of, presented
from diffox.service.api_reviews import PAGE_SIZE, PAGE_SIZE_MOST, _whole_number, choice
from diffox.service.settings import Settings, code_scans
from diffox.service.webhook import ALLOWED_STATUS

_NO_STORE = {"Cache-Control": "no-store"}
#: Why a page of checks has nothing to draw, as `console_scan._states` says it: GitHub did not give the reader's list, it
#: holds no repository, the account is not on, or the scan switch names none of the reader's repositories.
UNREADABLE, NO_REPOSITORY, ACCOUNT_OFF, NOT_ON, OK = "unreadable", "no_repository", "account_off", "not_on", "ok"


def _when(moment: Optional[dt.datetime]) -> Optional[str]:
    return None if moment is None else _instant(moment)


def _repository(rid: int, name: str) -> dict:
    return {"repository_id": int(rid), "full_name": name}


def facts(item: Any) -> dict:
    """What a rule kind's title and remedy are worded from, for the console to word them (`console_scan.secret_title`,
    `dependency_title`, `agent_title` and their remedies): a key's rule and the issuer it names, a dependency's package,
    version, how many known vulnerabilities and the version that fixes them, an agent or CI file's check."""
    if item.kind == "secret":
        return {"rule": item.rule.split(",")[0], "issuer": console_scan._issuer(item) or None}
    if item.kind == "dependency":
        return {"package": item.package, "version": item.version, "vulnerabilities": len(item.advisories),
                "fixed": item.fixed}
    return {"check": item.rule}


def problem_row(p: console_scan.Problem) -> dict:
    """One open problem of the list: its name, kind, severity, title, place, repository and the day it was seen."""
    f, i = p.finding, p.item
    if f is not None:
        title: dict = {"text": f.title, "lang": f.lang}
        place = _place(f)
    else:
        title = {"code": i.kind, "params": facts(i)}
        place = {"path": i.path, "line": i.line, "end_line": None}
    return {"problem_id": p.key, "kind": p.kind, "severity": p.severity, "title": title, "place": place,
            "repository": _repository(p.repository_id, p.repo), "seen_at": _when(p.seen)}


def problem_detail(p: console_scan.Problem) -> dict:
    """One problem whole: its row, the commit that was read and GitHub's address of its place there, and what its KIND has —
    a code finding's CWE, its excerpt with the lines it names marked, the model's three texts, when it was first seen and
    its fingerprint (what a reader closes it by); a key's or an agent file's masked line; a dependency's development tag;
    and a rule kind's remedy as a code and its facts."""
    out = {**problem_row(p), "commit": p.sha, "blob_url": p.github}
    if p.finding is not None:
        out["code"] = code_facts(p.finding)
    else:
        out["rule"] = rule_facts(p.item)
    return out


def code_facts(f: Any) -> dict:
    """What a code finding has beyond its row: its CWE, its excerpt with the lines it names marked, the model's three texts
    in the language it wrote them in, when it was first seen, its state, and its fingerprint, which a reader closes it by.
    ONE COPY for a problem whole and the report's findings."""
    return {"cwe": console_scan._cwe(f.cwe) or None,
            "excerpt": [{"line": number, "text": text,
                         "hit": number is not None and f.line_start <= number <= f.line_end} for number, text in f.excerpt],
            "model": {"attack_path": f.attacker_path, "impact": f.impact, "fix": f.fix, "lang": f.lang},
            "first_seen_at": _when(f.first_seen), "state": f.state,
            "fingerprint": code_scan_store.fingerprint(f.path, f.excerpt, lines=(f.line_start, f.line_end), cwe=f.cwe)}


def rule_facts(i: Any) -> dict:
    """What a rule item has beyond its row: a key's or an agent file's masked line, a dependency's development tag, and its
    remedy as a code and its facts. ONE COPY for a problem whole and the report's items."""
    return {"masked_line": i.shown if i.kind in ("secret", "agent") and i.shown else None,
            "development": i.dev if i.kind == "dependency" else None, "remedy": {"code": i.kind, "params": facts(i)}}


def _place(f: Any) -> dict:
    return {"path": f.path, "line": f.line_start, "end_line": f.line_end}


def rule_item(i: Any, problem_id: Optional[str]) -> dict:
    """One item of a rule check's report: its problem's name where it is an open problem (`None` for one worth knowing and
    no fault, `console_scan.NOT_A_PROBLEM`), its severity, title and remedy as a code and its facts, its place, and a key's or
    an agent file's masked line, or a dependency's development tag."""
    return {"problem_id": problem_id, "kind": i.kind, "severity": i.severity, "title": {"code": i.kind, "params": facts(i)},
            "place": {"path": i.path, "line": i.line, "end_line": None}, **rule_facts(i)}


def code_item(f: Any, problem_id: Optional[str]) -> dict:
    """One finding of a code scan's report: its problem's name where it is open, its fingerprint, severity, the model's
    title and texts in the language it wrote them in, its place, CWE and excerpt, when it was first seen, its state, and
    when a reader closed it."""
    return {"problem_id": problem_id, "severity": f.severity, "title": {"text": f.title, "lang": f.lang},
            "place": _place(f), **code_facts(f), "closed_at": _when(f.closed_at)}


#: How long a console waits before pressing again when another request held a repository's scan lock past the wait.
BUSY_RETRY_S = 5
#: A code scan issue's fingerprint as an address names it (`code_scan_store.fingerprint`).
_FINGERPRINT = re.compile(r"[0-9a-f]{32}")


def asked_answer(asked: scan_writes.Asked) -> JSONResponse:
    """A request for a check or a scan as the API answers it: `202` with the scan it queued, or `202` with `created: false`
    when one was already waiting — the console reads the report for either — or the refusal `scan_writes` came to."""
    if asked.outcome == scan_writes.NOT_ALLOWED:
        raise _not_on()
    if asked.outcome == scan_writes.RECENT:
        raise Problem(429, "rule_check_recent", detail="this repository was checked a moment ago",
                      retry_after_s=scan_store.AGAIN_AFTER_MINUTES * 60)
    if asked.outcome == scan_writes.NO_KEY:
        raise Problem(409, "key_missing", detail="the account stores no Anthropic key of its own; a code scan runs on it")
    if asked.outcome == scan_writes.BUSY:
        raise Problem(503, "busy", detail="another request is starting this repository's scan", retry_after_s=BUSY_RETRY_S)
    return JSONResponse({"created": asked.outcome == scan_writes.REQUESTED, "scan_id": asked.scan_id}, status_code=202,
                        headers=_NO_STORE)


def _not_on() -> Problem:
    """`409 account_not_allowed`, for a request about one repository or one problem of an account that is not on: the list
    says `account_off` (`_security`), and a report or a problem of the same account says why it is not answered rather than
    answering it, or calling it not found."""
    return Problem(409, "account_not_allowed", detail="the security checks are shown once the account is on")


def figure(fig: console_scan.Figure) -> dict:
    """A figure's decision: its open problems over the repositories it read, and the repositories that hold them, or why
    nothing is counted (`state`), never a 0 for that."""
    if fig.state != console_scan.DONE:
        return {"state": fig.state}
    out: dict = {"state": fig.state, "open": fig.open, "repositories_with_open": list(fig.where), "checked": fig.read}
    if fig.last is not None:
        out["last"] = {"full_name": fig.last[0], "at": _when(fig.last[1])}
    return out


def cell(c: Optional[console_scan.Cell]) -> Optional[dict]:
    if c is None:
        return None
    return {"state": c.state, **({"open": c.open, "worst": c.worst} if c.state == console_scan.OPEN else {})}


def mount(api: FastAPI, settings: Settings, *, connect: Callable[[], ContextManager[Any]],
          now: Callable[[], dt.datetime], github_request: Callable[..., tuple[int, dict]]) -> None:
    """Add the requests the module's docstring names to the API's application."""

    def _reader(raw: str, installation_id: int, *, on: bool) -> tuple:
        """`(family, status)`: the sign-in behind `raw` and its account's status, or `account_of`'s refusals — and with `on`,
        `409 account_not_allowed` for an account that is not on, SAID BEFORE GITHUB IS ASKED, so a request about one report
        or one problem says it whatever GitHub's list would have said."""
        with connect() as conn:
            family = authenticated(raw, conn, now()).family
            _read_at, _account, row = account_of(conn, family.family_id, installation_id)
        status = None if row is None else row[0]
        if on and status != ALLOWED_STATUS:
            raise _not_on()
        return family, status

    def _read(raw: str, installation_id: int, *, on: bool = False) -> tuple:
        """`(visible, state, rows, code, reports, coded)` for the reader of `raw`: what GitHub shows them (`None` when it did
        not say), why there is nothing to draw (`state`, `OK` when there is), and today's Güvenlik's reads over the list, in one
        connection opened after GitHub was asked. `on` is `_reader`'s."""
        family, status = _reader(raw, installation_id, on=on)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        with connect() as conn:
            rows, code = console._security_read(conn, settings, installation_id, visible, status)
            ids = [rid for rid, _name, _latest in rows]
            reports = scan_store.reports(conn, installation_id, ids)
            coded = code_scan_store.reports(conn, installation_id, [rid for rid in ids if rid in code])
        state = (UNREADABLE if visible is None else NO_REPOSITORY if not visible.repos
                 else ACCOUNT_OFF if status != ALLOWED_STATUS else NOT_ON if not rows else OK)
        return visible, state, rows, code, reports, coded

    def _scope(visible: Any) -> dict:
        return {"kind": "visible", "state": records.SCOPE_UNREADABLE if visible is None
                else records.SCOPE_CUT if visible.cut else records.SCOPE_OK}

    @api.get("/installations/{installation_id}/security")
    def _security(request: Request, installation_id: int):
        """Güvenlik: each kind's figure, the open problems a page at a time under a repository and a kind with each tab's
        count, and each repository's checks."""
        raw = presented(request)
        visible, state, rows, code, reports, coded = _read(raw, installation_id)
        size = _whole_number(request, "page_size", PAGE_SIZE, 1, PAGE_SIZE_MOST)
        page_no = _whole_number(request, "page", 1, 1)
        names = tuple(name for _rid, name, _latest in rows)
        answer: dict = {"scope": _scope(visible), "state": state, "repositories_offered": list(names)}
        # NOTHING TO DRAW IS SAID BEFORE ANY FILTER IS READ: a repository asked of a list GitHub did not give is not a
        # repository that list does not offer.
        if state != OK:
            return JSONResponse({**answer, "figures": None, "tabs": None, "problems": None, "repositories": []},
                                headers=_NO_STORE)
        repository = choice(request, "repository", names)
        rows = [row for row in rows if not repository or row[1] == repository]
        code_on = any(rid in code for rid, _name, _latest in rows)
        kinds = console_scan.PAGE_KINDS if code_on else console_scan.PAGE_KINDS[1:]
        kind = choice(request, "kind", kinds)
        listed = console_scan.problems(rows, reports, coded)
        shown = [p for p in listed if not kind or p.kind == kind]
        pages = max(1, -(-len(shown) // size))
        page_no = min(page_no, pages)
        found = console_scan.found_by(listed)
        figures = {k: figure(console_scan.rule_figure(k, rows, listed)) for k in console_scan.PAGE_KINDS[1:]}
        figures["code"] = figure(console_scan.code_figure(rows, code, listed)) if code_on else None
        return JSONResponse({
            **answer,
            "figures": figures,
            "tabs": {"all": len(listed), **{k: sum(1 for p in listed if p.kind == k) for k in kinds}},
            "problems": {"items": [problem_row(p) for p in shown[(page_no - 1) * size:page_no * size]],
                         "page": page_no, "page_size": size, "total": len(shown), "pages": pages},
            "repositories": [{
                "repository": _repository(rid, name),
                "last_checked_at": _when(latest.done.scanned_at) if latest.done is not None else None,
                "code": cell(console_scan.code_cell(rid, code[rid] if rid in code else None, found)) if code_on else None,
                # ONE CELL PER KIND, ALWAYS: before the first finished check the three share one state,
                # which today's page draws across them, and each kind carries it, so `rules.secret.state` is always there.
                "rules": {kind: cell(cells[kind] if isinstance(cells, dict) else cells)
                          for kind in console_scan.PAGE_KINDS[1:]},
            } for rid, name, latest in rows for cells in (console_scan.rule_cells(rid, latest, found),)],
        }, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/security/problems/{problem_id}")
    def _problem(request: Request, installation_id: int, problem_id: str):
        """One open problem whole (`problem_detail`), found among the reader's own repositories' problems or not at all."""
        raw = presented(request)
        visible, state, rows, code, reports, coded = _read(raw, installation_id, on=True)
        if state == UNREADABLE:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        found = next((p for p in console_scan.problems(rows, reports, coded) if p.key == problem_id), None)
        if found is None:
            raise Problem(404, "not_found")
        return JSONResponse({"scope": _scope(visible), **problem_detail(found)}, headers=_NO_STORE)

    @api.get("/installations/{installation_id}/repositories/{repository_id}/scan-report")
    def _report(request: Request, installation_id: int, repository_id: int):
        """One repository's report, as today's: its last rule check by kind, or the state it is in before the first, and
        for a repository the code switch names its code scan — the state it is in, and its last finished scan's open,
        closed and looks-fixed findings, with what changed since (a newer one under way, a later try that did not complete,
        or a branch that moved on). A repository the reader may not see here (`console.scannable`) is `404`."""
        raw = presented(request)
        family, _status = _reader(raw, installation_id, on=True)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        if visible is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        repo = console.scannable(settings, visible, repository_id)
        if repo is None:
            raise Problem(404, "not_found")
        coded_on = code_scans(settings, repo.full_name)
        with connect() as conn:
            scan, items = scan_store.report(conn, installation_id, repository_id)
            latest = scan_store.latest(conn, installation_id, [repository_id])[repository_id]
            code_scan, findings = (code_scan_store.report(conn, installation_id, repository_id) if coded_on
                                   else (None, []))
            code_latest = (code_scan_store.latest(conn, installation_id, [repository_id])[repository_id] if coded_on
                           else None)
        # EACH OPEN PROBLEM'S NAME IS THE LIST'S (`console_scan.problems`, over this one repository), so a report's item and
        # the problem Güvenlik lists are addressed alike; what is not an open problem has no name.
        named = console_scan.problems([(repository_id, repo.full_name, latest)],
                                      {repository_id: (scan, items)} if scan is not None else {},
                                      {repository_id: (code_scan, findings)} if code_scan is not None else {})
        names = {id(p.item if p.item is not None else p.finding): p.key for p in named}
        # THE LAST FINISHED CHECK IS ONE VALUE, the report's (`scan`): the state is decided over it, so a check that finished
        # between the report's read and `latest`'s cannot make the state say `done` over no sections, or the other way
        # round. `latest` still says what came since: a newer check under way, or one that failed.
        ruled = console_scan.rule_cells(repository_id, dataclasses.replace(latest, done=scan), {})
        rule_check = {
            "state": console_scan.DONE if isinstance(ruled, dict) else ruled.state,
            "newer_running": scan is not None and latest.waiting,
            "last": None if scan is None else {"branch": scan.branch, "commit": scan.head_sha,
                                               "checked_at": _when(scan.scanned_at)},
            "read": None if scan is None else {"files": scan.files, "config_files": scan.config_files,
                                               # A LOCKFILE LIST THE CHECK DID NOT RECORD IS `null`, never `[]`,
                                               # which would read as a tree with no lockfile.
                                               "lockfiles": None if scan.lockfiles is None else list(scan.lockfiles),
                                               "packages": scan.packages},
            "sections": None if scan is None else {
                kind: [rule_item(i, names[id(i)] if id(i) in names else None) for i in items if i.kind == kind]
                for kind in ("secret", "dependency", "agent")},
        }
        code: Optional[dict] = None
        if code_latest is not None:
            # NO FINISHED SCAN, NO LISTS: `null`, never three empty lists, which would read as a scan that found nothing.
            opened, closed, gone = (console_scan.code_lists(findings, items) if code_scan is not None
                                    else (None, None, None))
            settled = code_scan is not None and not code_latest.waiting
            failed = code_latest.failed
            code = {
                "state": (console_scan.DONE if code_scan is not None else console_scan.RUNNING if code_latest.waiting
                          else console_scan.FAILED if failed is not None else console_scan.NEVER),
                "newer_running": code_scan is not None and code_latest.waiting,
                "failure": (console_scan.failure_code(failed)
                            if code_scan is None and not code_latest.waiting and failed is not None else None),
                "last_try_failed": console_scan.failure_code(failed) if settled and failed is not None else None,
                "branch_moved": ({"commit": scan.head_sha}
                                 if settled and failed is None and scan is not None
                                 and console_scan._branch_changed(code_scan, scan) else None),
                "last": None if code_scan is None else {"branch": code_scan.branch, "commit": code_scan.head_sha,
                                                        "scanned_at": _when(code_scan.scanned_at)},
                "open": None if opened is None else [code_item(f, names[id(f)] if id(f) in names else None)
                                                     for f in opened],
                "closed": None if closed is None else [code_item(f, None) for f in closed],
                "look_fixed": None if gone is None else [code_item(f, None) for f in gone],
            }
        return JSONResponse({"scope": _scope(visible), "repository": _repository(repository_id, repo.full_name),
                             "rule_check": rule_check, "code_scan": code}, headers=_NO_STORE)

    # ---- what a reader does on Güvenlik ------------------------------------------------------------------------------

    def _writer(raw: str, installation_id: int, repository_id: int, *, code: bool) -> tuple:
        """`(family, repo)` for a write: the sign-in, an account that is on (`409` otherwise, before GitHub is asked), the
        person still reading it as GitHub answers NOW (`role_now`), and the repository a reader may see here
        (`console.scannable`; with `code` the code switch names it too) or `404`, the answer one that does not exist gets."""
        family, _status = _reader(raw, installation_id, on=True)
        role_now(connect, now, family, installation_id, github_request)
        visible = diary_access.visible_repositories(
            family.token, installation_id,
            read=lambda token, iid: github.installation_repositories(token, iid, request=github_request))
        if visible is None:
            raise Problem(503, "github_unavailable", detail="GitHub did not say which repositories you can see",
                          retry_after_s=GITHUB_RETRY_S)
        repo = console.scannable(settings, visible, repository_id)
        if repo is None or (code and not code_scans(settings, repo.full_name)):
            raise Problem(404, "not_found")
        return family, repo

    @api.post("/installations/{installation_id}/repositories/{repository_id}/rule-checks")
    def _rule_check(request: Request, installation_id: int, repository_id: int):
        """Ask for a rule check of one repository: keys, dependencies, agent and CI files. No key is needed; the same
        repository is checked again at most every `scan_store.AGAIN_AFTER_MINUTES`."""
        family, repo = _writer(presented(request), installation_id, repository_id, code=False)
        with connect() as conn:
            asked = scan_writes.request_rule_check(conn, installation_id=installation_id, repo=repo,
                                                   actor=console._customer(family))
        return asked_answer(asked)

    @api.post("/installations/{installation_id}/repositories/{repository_id}/code-scans")
    async def _code_scan(request: Request, installation_id: int, repository_id: int):
        """Ask for a code scan of one repository, run on the account's own Anthropic key and the repository's own product,
        its texts written in `lang` (the body's, one of `language.AVAILABLE`)."""
        raw, sent = presented(request), (await request.body(), request.headers.get("content-type", ""))
        return await run_in_threadpool(_start_scan, raw, installation_id, repository_id, sent)

    def _start_scan(raw: str, installation_id: int, repository_id: int, sent: tuple) -> JSONResponse:
        """The code scan's write, once the body is read; who is asking is settled before the body is (`_writer`)."""
        family, repo = _writer(raw, installation_id, repository_id, code=True)
        body = json_of(*sent)
        if not isinstance(body, dict) or set(body) != {"lang"} or body["lang"] not in language.AVAILABLE:
            raise Problem(400, "validation_failed", fields=[{"name": "lang", "code": "not_offered"}],
                          offered=list(language.AVAILABLE))
        with connect() as conn:
            asked = scan_writes.request_code_scan(conn, settings, installation_id=installation_id, repo=repo,
                                                  actor=console._customer(family), lang=body["lang"], trigger="manual")
        return asked_answer(asked)

    def _closure(request: Request, installation_id: int, repository_id: int, fingerprint: str, *,
                 close: bool) -> JSONResponse:
        """Close a code scan's issue, or open it again, by its fingerprint: one open issue of the repository's latest
        finished scan (`code_scan_store.finding_by_mark`), or `404`. A repeat changes nothing and leaves no row
        (`changed: false`)."""
        family, repo = _writer(presented(request), installation_id, repository_id, code=True)
        if not _FINGERPRINT.fullmatch(fingerprint):
            raise Problem(404, "not_found")
        write = scan_writes.close_finding if close else scan_writes.reopen_finding
        with connect() as conn:
            finding_id = code_scan_store.finding_by_mark(conn, installation_id, repository_id, fingerprint)
            done = (scan_writes.NOT_FOUND if finding_id is None
                    else write(conn, installation_id=installation_id, repo=repo, finding_id=finding_id,
                               actor=console._customer(family)))
            if done == scan_writes.NOT_FOUND:
                raise Problem(404, "not_found")
            at = code_scan_store.closed_at(conn, installation_id, repository_id, fingerprint)
        return JSONResponse({"fingerprint": fingerprint, "closed_at": _when(at), "changed": done == scan_writes.CHANGED},
                            headers=_NO_STORE)

    @api.put("/installations/{installation_id}/repositories/{repository_id}/code-findings/{fingerprint}/closure")
    def _close(request: Request, installation_id: int, repository_id: int, fingerprint: str):
        """Close a code scan's issue for good: it stays closed while its code stays the same."""
        return _closure(request, installation_id, repository_id, fingerprint, close=True)

    @api.delete("/installations/{installation_id}/repositories/{repository_id}/code-findings/{fingerprint}/closure")
    def _reopen(request: Request, installation_id: int, repository_id: int, fingerprint: str):
        """Open a closed issue again."""
        return _closure(request, installation_id, repository_id, fingerprint, close=False)
