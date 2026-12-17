"""WHAT IS LEFT HERE (2026-12-11). The pages this module drew for the customer left with the console this server drew; the
console is the build `console_files` serves. Güvenlik's decisions over the security checks and the code scan
(`problems`, `rule_figure`, `code_figure`, `found_by`, `problem_fact`), which the API's security and home answer. The
paragraphs below were written for the pages, and describe what those decisions were made for.

The console's security pages: Güvenlik, security's own page across the reader's repositories (the design of 2026-11-14,
`Konsol-Guvenlik.dc.html`), and one repository's report by kind, with the
states between them (3). Güvenlik took the place of the two sections the diary's first page drew (1A): what the checks found
in every repository, by severity, beside the detail of the one chosen, and under it the repositories' table with today's ways
to ask for a check and a scan.

EVERY SENTENCE OF THE THREE RULE KINDS IS A TEMPLATE AND NO MODEL WRITES ONE: a finding's title and its remedy are fixed per
rule, in six languages. THE KOD COLUMN AND SECTION ARE THE ONE PLACE A MODEL'S WORDS ARE DRAWN: a code scan's title
and three texts are written in the reader's language by the scan itself
(`look.scan.present`), and this page draws them as text — escaped, never as markup — in a `lang` of their own.

"NONE FOUND" AND "NOT LOOKED AT" ARE NEVER ONE CELL (`security.report`): a repository with no lockfile says so in words,
because "0" there would be a record of the wrong thing. The code scan keeps it too: a repository never scanned offers the scan, a
scan that found nothing says "no issues found" with the commit, the time and the duration it is about, and one running says
when it began and how.

THE CODE SCAN HAS A PLACE OF ITS OWN (the design that replaced the Kod column): on
Güvenlik its own figure, tab and column, and on a repository's report a section above the rule checks, each part with its one
action — whatever the rule check's state, since the scan does not wait for it. THE FIGURE, THE COLUMN, THE BUTTON AND THE SECTION
ARE ONE FEATURE (`settings.code_scans`): none of them is drawn for a repository the switch does not name, and a page whose
repositories it names none of is what it was before the code scan existed. A button without the section that shows what it
found would charge a customer's credit for a scan they could not read.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import urllib.parse
from dataclasses import dataclass, replace
from typing import Any, Mapping, NamedTuple, Optional, Sequence

from diffox.security.credentials import RULES
from diffox.look.scan_finding import GONE, Finding, cwe_number
from diffox.security.report import SEVERITIES, Item
from diffox.service import code_scan_store, fmt, kit
from diffox.service.code_scan_store import CodeLatest, CodeScanRow
from diffox.service.language import tx
from diffox.service.own_key import KEY_MISSING_WORD, KEY_NO_CREDIT_WORD, KEY_REFUSED_WORD
from diffox.service.scan_store import Latest, ScanRow

_ISSUER = {rule.key: rule.issuer for rule in RULES}


def agent_title(check: str) -> str:
    return {
        "W1_ai_on_pull_request_target": tx("An AI agent workflow runs on pull_request_target"),
        "W3_ai_unsafe_agent_flag": tx("Anyone can start this agent"),
        "S3_allow_broad": tx("The agent may run any shell command"),
        "S4_defaultMode": tx("The agent works without asking for permission"),
        "V1_tasks_runOn_folderOpen": tx("A VS Code task runs when the folder is opened"),
        "V2_settings_agent_autoapprove_or_trust": tx("VS Code approves the agent's commands by itself"),
        "S3b_allow_exec_equivalent": tx("The agent may run an interpreter or a downloader without asking"),
        "S6_enableAllProjectMcpServers": tx("Every MCP server the project declares is enabled without asking"),
        "M1_unpinned_runner": tx("An MCP server is started from an unpinned package"),
        "M2_remote_server": tx("An MCP server is reached over the network"),
    }[check]


def agent_remedy(check: str) -> str:
    return {
        "W1_ai_on_pull_request_target": tx("A pull_request_target workflow runs with this repository's secrets for pull "
                                           "requests from forks. Run the agent on pull_request, or check out nothing the "
                                           "pull request controls."),
        "W3_ai_unsafe_agent_flag": tx("Let only people with write access start the agent, and keep untrusted text out of "
                                      "its prompt."),
        "S3_allow_broad": tx("Allow the commands the agent needs instead of every command."),
        "S4_defaultMode": tx("Keep the default permission mode, so the agent asks before it edits or runs anything."),
        "V1_tasks_runOn_folderOpen": tx("Run the task by hand, so opening the folder cannot start it."),
        "V2_settings_agent_autoapprove_or_trust": tx("Turn automatic approval off, so each command the agent runs is "
                                                     "confirmed."),
        "S3b_allow_exec_equivalent": tx("Allow the scripts the agent needs instead of the whole interpreter."),
        "S6_enableAllProjectMcpServers": tx("Enable the servers one by one, so a server added in a pull request is not "
                                            "trusted by itself."),
        "M1_unpinned_runner": tx("Pin the package to a version, so a new release cannot change what runs."),
        "M2_remote_server": tx("Worth knowing: the agent sends data to this server. Make sure you trust whoever runs it."),
    }[check]


def _issuer(item: Item) -> str:
    return _ISSUER.get(item.rule.split(",")[0], "")


def secret_title(item: Item) -> str:
    return tx("A live {issuer} key", issuer=_issuer(item)) if _issuer(item) else tx("A live key")


def secret_remedy(item: Item) -> str:
    if item.rule.split(",")[0] == "aws-access-key-id":
        return tx("This is an AWS access key ID; its secret usually sits close by. Deactivate it in AWS IAM and load the "
                  "new one from the environment. Deleting the line does not take it out of the git history.")
    return tx("Revoke it in {issuer} and load the new one from the environment. Deleting the line does not take it out "
              "of the git history.", issuer=_issuer(item) or tx("the issuer's console"))


def _blob(repo: str, sha: Optional[str], path: str, line: Optional[int], line_end: Optional[int] = None) -> str:
    """GitHub's address of a file at a commit, on `line` (and through `line_end` when that is a later line)."""
    where = f"#L{line}" if line else ""
    if line and line_end and line_end > line:
        where += f"-L{line_end}"
    return f"https://github.com/{repo}/blob/{sha or 'HEAD'}/{urllib.parse.quote(path)}{where}"


# --- the two forms that ask for a check and a scan ---------------------------------------------------------------------


# --- one repository's report (2A) ---------------------------------------------------------------------------------


# --- the report's Kod section -----------------------------------------------------------------------------------------


_LANG = re.compile(r"[a-z]{2,3}")


def _cwe(text: str) -> str:
    """A finding's CWE as the page words it, `CWE-89`, or "" for one the model wrote without a number (`cwe_number`)."""
    number = cwe_number(text)
    return f"CWE-{number}" if number is not None else ""


def _lang_attr(code: str) -> str:
    """The `lang` a model's text is marked with, when the code is a language code and nothing else."""
    return f' lang="{kit.e(code)}"' if _LANG.fullmatch(code or "") else ""


def _branch_changed(scan: CodeScanRow, rules: ScanRow) -> bool:
    """Whether the default branch moved on after this code scan: a rule check LATER than the scan saw another commit. A check
    from before the scan that names another commit says nothing — the scan may have read the newer one."""
    return bool(scan.head_sha and rules.head_sha and scan.head_sha != rules.head_sha
                and scan.scanned_at and rules.scanned_at and rules.scanned_at > scan.scanned_at)


def _code_place(f: Finding) -> str:
    return f"{f.path}:{f.line_start}" if f.line_start == f.line_end else f"{f.path}:{f.line_start}-{f.line_end}"


#: Why a code scan could not be completed, as both consoles say it: the account's own key refused by Anthropic, out of credit,
#: or anything else.
KEY_REFUSED, KEY_NO_CREDIT, KEY_MISSING, OTHER = "key_refused", "key_no_credit", "key_missing", "other"


def failure_code(failed: CodeScanRow) -> str:
    """A failed code scan's reason (`KEY_REFUSED`, `KEY_NO_CREDIT`, `KEY_MISSING` — the account stored no key when it ran,
    2026-12-08 — or `OTHER`), the decision `_why_failed` and `_last_try` word and the API answers."""
    return {KEY_REFUSED_WORD: KEY_REFUSED, KEY_NO_CREDIT_WORD: KEY_NO_CREDIT,
            KEY_MISSING_WORD: KEY_MISSING}.get(failed.error or "", OTHER)


def code_lists(findings: Sequence[Finding], items: Sequence[Item]) -> tuple[list, list, list]:
    """`(open, closed, gone)`: THE THREE LISTS OF ONE CODE SCAN the report draws — the
    open findings, the ones a reader closed, and the ones whose code changed — each without a rule's twin at its place
    (`code_scan_store.without_twins`, against the agent and CI items of the same repository's last rule check, `items`)."""
    places = [(i.path, i.line) for i in items if i.kind == "agent" and i.line is not None]
    listed = code_scan_store.without_twins(findings, places)
    return ([f for f in listed if f.state != GONE and f.closed_at is None],
            [f for f in listed if f.state != GONE and f.closed_at is not None],
            [f for f in listed if f.state == GONE])


def severities() -> tuple:
    """Every severity this page words: `security.report.SEVERITIES`."""
    return SEVERITIES


# --- the opening page's notes: a repository's open problems (the design of 2026-11-14) ---------------------------------

#: A severity that is NOT a problem: `security.report` gives `info` to what is "worth knowing, not a fault" (an MCP server
#: reached over the network), so the report lists it and the opening page's notes do not call it open.
NOT_A_PROBLEM = ("info",)
#: A severity → the dot of its note (`console_home.TONES`: red, amber, blue). The two heaviest are red; a severity nobody
#: rated (`unknown`, an advisory without a score) is a problem of unknown weight and takes the quietest dot.
#: A security note's dot by its heaviest severity: the page draws it, and the API answers it to rank notes alike.
NOTE_TONE = {"critical": "crit", "high": "crit", "medium": "warn", "low": "info", "unknown": "info"}


def _weight(severity: str) -> int:
    """Where a severity stands among the report's (`SEVERITIES`, the heaviest first): the code scan's four are four of them."""
    return SEVERITIES.index(severity)


def worst_open(latest: Latest, code: Optional[CodeLatest] = None) -> Optional[str]:
    """The heaviest severity among what a repository's latest finished checks left open, or `None` when they left nothing
    that is a problem: read from the rows Güvenlik's table counts (`scan_store.latest`'s worst per kind, and
    `code_scan_store.latest`'s over the open findings), so no report is opened to rank the repositories. A kind whose
    heaviest item is `NOT_A_PROBLEM` holds no problem at all, its heaviest being its heaviest."""
    found = [worst for _n, worst in latest.counts.values() if worst is not None and worst not in NOT_A_PROBLEM]
    if code is not None and code.counts[0] and code.counts[1] is not None:
        found.append(code.counts[1])
    return min(found, key=_weight) if found else None


class ProblemFact(NamedTuple):
    """ONE REPOSITORY'S OPEN SECURITY PROBLEMS AS THE OPENING PAGE DECIDES THEM, which the page words (`problem_note`) and the
    API answers (`api_home`): the repository, the heaviest problem's severity, whether it is the code scan's (the note then
    leads to that section), how many problems are open, whether the one open problem is a live key and whose (`issuer`,
    `None` where the check named none), where the heaviest one is (`path:line`), and when it was found."""
    repository_id: int
    full_name: str
    severity: str
    code: bool
    open: int
    live_key: bool
    issuer: Optional[str]
    where: str
    at: Optional[dt.datetime]


def problem_fact(name: str, repository_id: int, *, scan: Optional[ScanRow], items: Sequence[Item],
                 code_scan: Optional[CodeScanRow] = None, findings: Sequence[Finding] = ()) -> Optional[ProblemFact]:
    """One repository's open security problems, or `None` when its reports hold none.

    WHAT IS OPEN IS WHAT THE REPORT DRAWS AS OPEN, from the report's own two lists (`scan_store.report`,
    `code_scan_store.report`): every item of the last rule check that is a problem (`NOT_A_PROBLEM` left out), and the code
    scan's findings that are not `gone`, not closed by a reader and not a rule's twin (`without_twins`, `_code_section`'s
    three conditions). The count, the severity, the place and the date are all read from that one list, the heaviest
    first: the count cannot name more than the place's list holds."""
    # `(severity, is the code scan's, where, when, the item)`, the heaviest first; a rule's item before the code scan's at
    # one weight, and each list in its own order (the report's).
    found = ([(i.severity, False, f"{i.path}:{i.line}" if i.line else i.path, scan.scanned_at if scan else None, i)
              for i in open_items(items)]
             + [(f.severity, True, _code_place(f), f.first_seen or (code_scan.scanned_at if code_scan else None), f)
                for f in open_findings(findings, items)])
    if not found:
        return None
    found.sort(key=lambda row: (_weight(row[0]), row[1]))
    severity, coded, where, when, first = found[0]
    live = len(found) == 1 and not coded and first.kind == "secret"
    return ProblemFact(repository_id=int(repository_id), full_name=name, severity=severity, code=coded, open=len(found),
                       live_key=live, issuer=(_issuer(first) or None) if live else None, where=where, at=when)


def open_items(items: Sequence[Item]) -> list:
    """The rule check's items that are problems, in the report's order: every one but a `NOT_A_PROBLEM`'s. ONE READING for
    the opening page's notes (`problem_note`) and Güvenlik (`problems`)."""
    return [i for i in items if i.severity not in NOT_A_PROBLEM]


def open_findings(findings: Sequence[Finding], items: Sequence[Item]) -> list:
    """The code scan's findings that are open, in rank order: not a rule's twin at its place (`without_twins`, against the
    agent and CI items of the same repository's last rule check, `items`), not `gone`, and not closed by a reader —
    `_code_section`'s three conditions. ONE READING for the opening page's notes and Güvenlik."""
    places = [(i.path, i.line) for i in items if i.kind == "agent" and i.line is not None]
    return [f for f in code_scan_store.without_twins(findings, places) if f.state != GONE and f.closed_at is None]


# --- Güvenlik, security's own page (the design of 2026-11-14, `Konsol-Guvenlik.dc.html`) -------------------------------
#
# THE READER'S OWN REPOSITORIES AND NO OTHER: every figure, row and detail is read over `console._security_read`'s rows —
# the repositories the reader's own token reaches that the scan switch names, in an allowed account — the read the diary's
# first page drew its two security sections from. A repository outside them contributes no row, no count and no detail,
# also when its problem is asked for by address: the address is matched against the page's own list and nothing else.

#: The page's four kinds, in the order its figures, its tabs and its repositories' columns stand: the code scan's findings,
#: then the rules' keys, dependencies, and agent and CI settings (`security.report.KINDS`' three in the design's order).
PAGE_KINDS = ("code", "secret", "dependency", "agent")
_RULE_KINDS = PAGE_KINDS[1:]


def dependency_title(item: Item) -> str:
    """A vulnerable dependency's one line, a template as every rule kind's is: the package at its version, how many known
    vulnerabilities, and the version that fixes them — or that none does yet."""
    n, package, version, fixed = len(item.advisories), item.package or "", item.version or "", item.fixed
    if fixed:
        return (tx("{package} {version}: 1 known vulnerability, {fixed} fixes it", package=package, version=version,
                   fixed=fixed) if n == 1
                else tx("{package} {version}: {n} known vulnerabilities, {fixed} fixes them", package=package,
                        version=version, n=fmt.number(n), fixed=fixed))
    return (tx("{package} {version}: 1 known vulnerability, no fix yet", package=package, version=version) if n == 1
            else tx("{package} {version}: {n} known vulnerabilities, no fix yet", package=package, version=version,
                    n=fmt.number(n)))


def dependency_remedy(item: Item) -> str:
    """What to do about a vulnerable dependency: the version to move to, or — where none is released — what the check does
    meanwhile (`osv_refresh`: every day)."""
    if item.fixed:
        return tx("Upgrade {package} to {fixed} or later.", package=item.package or "", fixed=item.fixed)
    return tx("No released version fixes it yet. The advisories are matched against your dependencies again every day.")


def problem_key(repository_id: int, kind: str, *what: Any) -> str:
    """A problem's name in the address: a digest of its repository, its kind and what it is — a code finding's fingerprint
    (`code_scan_store.fingerprint`), a rule item's rule, place and package — so the same problem keeps its name across
    scans and rematches (a row's id does not: a rematch rewrites the dependencies, a scan its findings), and the address
    says nothing of what it names."""
    text = "\n".join(str(part) for part in (int(repository_id), kind, *what))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Problem:
    """One open problem of Güvenlik's list. `kind` is one of `PAGE_KINDS`; `item` is the rule check's (a rule kind) and
    `finding` the code scan's (`code`), the other `None`. `sha` is the commit the check or the scan read, at which the way to
    GitHub opens the file. `seen` is the day the list says ("Görüldü"): a code finding's first sighting, and for a rule kind
    the check that wrote it — the last rule check, or for a dependency the daily rematch that last rewrote the list
    (`rematched_at`) — and `None` where the records hold none. `key` names it in the address (`problem=`, `problem_key`)."""

    key: str
    repository_id: int
    repo: str
    kind: str
    severity: str
    sha: Optional[str]
    seen: Optional[dt.datetime]
    item: Optional[Item] = None
    finding: Optional[Finding] = None

    @property
    def title(self) -> str:
        """The problem in one line: the model's title for a code finding, else its rule's template."""
        if self.finding is not None:
            return self.finding.title
        if self.kind == "secret":
            return secret_title(self.item)
        if self.kind == "dependency":
            return dependency_title(self.item)
        return agent_title(self.item.rule)

    @property
    def lang(self) -> str:
        """The `lang` attribute of what the model wrote (`_lang_attr`), "" for a template, which is the page's language."""
        return _lang_attr(self.finding.lang) if self.finding is not None else ""

    @property
    def place(self) -> str:
        """The file and line as text: a code finding's span (`_code_place`), an item's `path:line` or its path."""
        if self.finding is not None:
            return _code_place(self.finding)
        return f"{self.item.path}:{self.item.line}" if self.item.line else self.item.path

    @property
    def github(self) -> str:
        """GitHub's address of the place, at the commit that was read (`_blob`)."""
        if self.finding is not None:
            f = self.finding
            return _blob(self.repo, self.sha, f.path, f.line_start, f.line_end)
        return _blob(self.repo, self.sha, self.item.path, self.item.line)

    @property
    def remedy(self) -> str:
        """A rule kind's remedy, its template; the code scan's is the model's own `fix`, drawn with its two other texts."""
        if self.kind == "secret":
            return secret_remedy(self.item)
        if self.kind == "dependency":
            return dependency_remedy(self.item)
        return agent_remedy(self.item.rule)


def problems(rows: Sequence[tuple], reports: Mapping[int, tuple], coded: Mapping[int, tuple]) -> list:
    """Güvenlik's list: every open problem of the repositories `rows` names (`(repository_id, full_name, Latest)`,
    `console._security_read`'s), read from each one's last finished rule check (`reports`, `scan_store.reports`) and, for
    one the code switch names, its last finished code scan (`coded`, `code_scan_store.reports`) — open as the opening page's
    notes and the report call it (`open_items`, `open_findings`). The worst first, then the newest, then by repository and in
    each report's own order. A repository `rows` does not name contributes nothing, whatever the two readings hold. Two
    problems that read alike keep apart in the address: the second's key takes a suffix."""
    found = []
    for rid, name, _latest in rows:
        scan, items = reports[rid] if rid in reports else (None, [])
        for i in open_items(items):
            seen = (scan.rematched_at or scan.scanned_at) if i.kind == "dependency" else scan.scanned_at
            found.append(Problem(problem_key(rid, i.kind, i.rule, i.path, i.line, i.package, i.version), rid, name, i.kind,
                                 i.severity, scan.head_sha, seen, item=i))
        if rid in coded:
            code_scan, findings = coded[rid]
            for f in open_findings(findings, items):
                mark = code_scan_store.fingerprint(f.path, f.excerpt, lines=(f.line_start, f.line_end), cwe=f.cwe)
                found.append(Problem(problem_key(rid, "code", mark), rid, name, "code", f.severity, code_scan.head_sha,
                                     f.first_seen, finding=f))
    named: dict = {}
    for n, p in enumerate(found):
        twice = named.get(p.key, 0)
        named[p.key] = twice + 1
        if twice:
            found[n] = replace(p, key=f"{p.key}-{twice}")
    ordered = sorted(enumerate(found), key=lambda pair: (
        _weight(pair[1].severity), -pair[1].seen.timestamp() if pair[1].seen is not None else float("inf"),
        pair[1].repo.casefold(), pair[0]))
    return [p for _n, p in ordered]


#: What a figure or a repository's cell of Güvenlik is, as a decision both consoles read (`Figure`, `Cell`) and each words
#: its own way: this page in its sentences, the API as these words. `OPEN` and `CLEAN` are a finished look that left problems
#: or none; `RUNNING` one under way with none finished; `FAILED` the last one could not be looked at; `NEVER` none yet;
#: `NOTHING_TO_READ` a finished look that found no file of the kind (no lockfile, no agent or CI file).
DONE, OPEN, CLEAN, RUNNING, FAILED, NEVER, NOTHING_TO_READ = (
    "done", "open", "clean", "running", "failed", "never", "nothing_to_read")
#: A moment before every other, which only breaks a tie between two scans that recorded none.
_EARLIEST = dt.datetime.min.replace(tzinfo=dt.timezone.utc)


class Figure(NamedTuple):
    """One figure of Güvenlik as a decision (`rule_figure`, `code_figure`). `state` is `DONE`, with `open` problems held by
    the repositories `where` names (by name) over `read` repositories whose last check read the kind, or scanned; or why
    nothing is counted — `RUNNING`, `NEVER` or `NOTHING_TO_READ` — which is never a 0. `last` is the code scan's repository
    scanned last and when it was, `(name, scanned_at)`."""
    state: str
    open: Optional[int] = None
    where: tuple = ()
    read: int = 0
    last: Optional[tuple] = None


def rule_figure(kind: str, rows: Sequence[tuple], listed: Sequence[Problem]) -> Figure:
    """One rule kind's figure: its open problems over the repositories whose last finished check read that kind.
    "NONE FOUND" AND "NEVER CHECKED" ARE NEVER ONE NUMBER: with no check finished it is `RUNNING` or `NEVER`, and with
    nothing of the kind to read in any of them `NOTHING_TO_READ`."""
    done = [(name, latest) for _rid, name, latest in rows if latest.done is not None]
    if not done:
        return Figure(RUNNING if any(latest.waiting for _rid, _name, latest in rows) else NEVER)
    read = [name for name, latest in done if latest.read[kind]]
    if not read:
        return Figure(NOTHING_TO_READ)
    mine = [p for p in listed if p.kind == kind]
    return Figure(DONE, len(mine), tuple(sorted({p.repo for p in mine}, key=str.casefold)), len(read))


def code_figure(rows: Sequence[tuple], code: Mapping[int, CodeLatest], listed: Sequence[Problem]) -> Figure:
    """The code scan's figure: its open findings over the repositories the code switch names, the repositories that hold
    them, and the repository scanned last. A set of repositories none of which was ever scanned is `RUNNING` while one runs
    and `NEVER` otherwise, never 0."""
    coded = [(rid, name) for rid, name, _latest in rows if rid in code]
    done = [(name, code[rid].done) for rid, name in coded if code[rid].done is not None]
    if not done:
        return Figure(RUNNING if any(code[rid].waiting for rid, _name in coded) else NEVER)
    name, last = max(done, key=lambda pair: (pair[1].scanned_at is not None, pair[1].scanned_at or _EARLIEST,
                                             pair[1].scan_id))
    mine = [p for p in listed if p.kind == "code"]
    return Figure(DONE, len(mine), tuple(sorted({p.repo for p in mine}, key=str.casefold)), len(done),
                  (name, last.scanned_at))


class Cell(NamedTuple):
    """One cell of a repository's row on Güvenlik as a decision (`code_cell`, `rule_cells`): `OPEN` with `open` problems and
    the `worst` of them, `CLEAN`, `RUNNING`, `FAILED`, `NEVER` or `NOTHING_TO_READ`."""
    state: str
    open: Optional[int] = None
    worst: Optional[str] = None


def found_by(listed: Sequence[Problem]) -> dict:
    """`{(repository_id, kind): [severity, …]}` over a list of problems: what each cell of the repositories' table counts,
    so the table and the list cannot say two things."""
    found: dict = {}
    for p in listed:
        found.setdefault((p.repository_id, p.kind), []).append(p.severity)
    return found


def _counted(found: Mapping[tuple, list], rid: int, kind: str) -> Optional[Cell]:
    severities = found.get((rid, kind), [])
    return Cell(OPEN, len(severities), min(severities, key=_weight)) if severities else None


def code_cell(rid: int, code: Optional[CodeLatest], found: Mapping[tuple, list]) -> Optional[Cell]:
    """A repository's code scan cell, `None` for one the code switch does not name: scanning, its open findings or none,
    could not be looked at, or not looked at yet — the store's own state (`CodeLatest`), the count the list's (`found`)."""
    if code is None:
        return None
    if code.waiting:
        return Cell(RUNNING)
    if code.done is not None:
        return _counted(found, rid, "code") or Cell(CLEAN)
    return Cell(FAILED) if code.failed is not None else Cell(NEVER)


def rule_cells(rid: int, latest: Latest, found: Mapping[tuple, list]) -> "dict[str, Cell] | Cell":
    """A repository's rule cells: once a rule check finished, one per kind (`_RULE_KINDS`) — its open problems, none, or no
    file of the kind to read — and before the first, ONE state across the three: checking, could not be looked at, or not
    looked at yet."""
    if latest.done is not None:
        return {kind: _counted(found, rid, kind) or (Cell(CLEAN) if latest.read[kind] else Cell(NOTHING_TO_READ))
                for kind in _RULE_KINDS}
    return Cell(RUNNING if latest.waiting else FAILED if latest.failed is not None else NEVER)
