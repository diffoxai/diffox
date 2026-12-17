"""The three things a reader does on Güvenlik, written once for both consoles (2026-12-08, the API's security writes): ask
for a rule check of a repository, ask for a code scan of one, and close or reopen an issue of a code scan. The API's
routes (`api_security`) call these, after checking who may and which repository; what happens once they have is here. The
console this server drew called them too, until it left on 2026-12-11.

EVERY ONE NOW LEAVES A ROW IN THE SETTINGS HISTORY (`records.record_action`, on the caller's connection, so it commits with
the change it records): `rule_check_requested`, `code_scan_requested`, `code_finding_closed` and `code_finding_reopened`,
each naming the repository. A rule check also keeps who asked for it on its row (`repo_scans.requested_by`), as a code scan
always did. A repeat that changes nothing — a check already waiting, an issue already closed — writes no row.

THE SAME CHECKS, IN TODAY'S ORDER: an account that is not on asks for nothing (`scan_store.allowed`); a rule check asked
again within `scan_store.AGAIN_AFTER_MINUTES` is refused, as today; a code scan needs the account's own Anthropic key, which
pays for it (`records.held_back`); and a code scan whose repository lock is still held after the wait is `BUSY`, with nothing
written. The product a code scan runs on is the repository's own, as a review's is: the reader picks no model.
"""
from __future__ import annotations

import sys
from typing import Any, NamedTuple, Optional

import psycopg

from diffox import pricing
from diffox.service import code_scan_store, preferences, records, scan_store
from diffox.service.settings import Settings

#: What a request came to. `REQUESTED` queued a new check or scan; `WAITING` found one already waiting and queued nothing;
#: `NOT_ALLOWED` the account is not on; `RECENT` a rule check was asked for too lately; `NO_KEY` the account stores no key of
#: its own; `BUSY` another request held the repository's scan lock past the wait.
REQUESTED, WAITING, NOT_ALLOWED, RECENT, NO_KEY, BUSY = "requested", "waiting", "not_allowed", "recent", "no_key", "busy"
#: What closing or reopening came to: the issue changed, it was already so, or it is no open issue of the repository's latest
#: finished scan (one of an older scan, of another repository, or one that reads `gone`).
CHANGED, UNCHANGED, NOT_FOUND = "changed", "unchanged", "not_found"


class Asked(NamedTuple):
    """A request's outcome and, for `REQUESTED`, the scan it queued."""
    outcome: str
    scan_id: Optional[int] = None


def request_rule_check(conn: Any, *, installation_id: int, repo: Any, actor: dict) -> Asked:
    """Ask for a rule check of `repo` (`diary_access.Repo`), for the person `actor` names (an `actions` row's actor columns)."""
    if not scan_store.allowed(conn, installation_id):
        return Asked(NOT_ALLOWED)
    if scan_store.queued_lately(conn, installation_id, repo.id):
        return Asked(RECENT)
    scan_id = scan_store.queue_scan(conn, installation_id=installation_id, repository_id=repo.id, repo=repo.full_name,
                                    requested_by=actor["actor_github_id"])
    if scan_id is None:
        return Asked(WAITING)
    records.record_action(conn, **actor, installation_id=installation_id, action="rule_check_requested",
                          target=repo.full_name, after={"repository_id": int(repo.id), "scan_id": scan_id})
    return Asked(REQUESTED, scan_id)


def request_code_scan(conn: Any, settings: Settings, *, installation_id: int, repo: Any, actor: dict, lang: str,
                      trigger: str) -> Asked:
    """Ask for a code scan of `repo`, in `lang`, by `trigger` (`code_scan_store.TRIGGERS`' word: the button's or the question
    box's), on the repository's own product. A `BUSY` ends the transaction it found broken, so the caller's connection leaves
    clean, and says so in the journal."""
    if not scan_store.allowed(conn, installation_id):
        return Asked(NOT_ALLOWED)
    if records.held_back(conn, installation_id) == records.HELD_NO_KEY:
        return Asked(NO_KEY)
    chosen = preferences.choose(
        preferences.resolve(conn, installation_id, repo.full_name, repository_id=repo.id), settings, repo.full_name)
    product = pricing.book_for_arm(chosen.arm).mode
    try:
        scan_id = code_scan_store.queue_code_scan(
            conn, installation_id=installation_id, repository_id=repo.id, repo=repo.full_name, product=product,
            lang=lang, trigger=trigger, requested_by=actor["actor_github_id"])
    except psycopg.errors.LockNotAvailable:
        conn.rollback()
        print(f"diffox: code scan of {repo.full_name} (installation {installation_id}): another request held the "
              "repository's scan lock past the wait, so nothing was queued", file=sys.stderr)
        return Asked(BUSY)
    if scan_id is None:
        return Asked(WAITING)
    records.record_action(conn, **actor, installation_id=installation_id, action="code_scan_requested",
                          target=repo.full_name,
                          after={"repository_id": int(repo.id), "scan_id": scan_id, "product": product, "trigger": trigger})
    return Asked(REQUESTED, scan_id)


def _mark_of(conn: Any, installation_id: int, repo: Any, finding_id: int) -> Optional[str]:
    return code_scan_store.finding_mark(conn, installation_id, repo.id, finding_id)


def close_finding(conn: Any, *, installation_id: int, repo: Any, finding_id: int, actor: dict) -> str:
    """Close one open issue of the repository's latest code scan for good (`code_scan_store.close`)."""
    mark = _mark_of(conn, installation_id, repo, finding_id)
    if mark is None:
        return NOT_FOUND
    if code_scan_store.closed_at(conn, installation_id, repo.id, mark) is not None:
        return UNCHANGED
    code_scan_store.close(conn, installation_id, repo.id, finding_id, closed_by=actor["actor_github_id"])
    records.record_action(conn, **actor, installation_id=installation_id, action="code_finding_closed",
                          target=repo.full_name, after={"repository_id": int(repo.id), "fingerprint": mark})
    return CHANGED


def reopen_finding(conn: Any, *, installation_id: int, repo: Any, finding_id: int, actor: dict) -> str:
    """Open a closed issue again (`code_scan_store.reopen`). The row it leaves keeps who reopened it, which the closure's
    own row, deleted, cannot."""
    mark = _mark_of(conn, installation_id, repo, finding_id)
    if mark is None:
        return NOT_FOUND
    if code_scan_store.closed_at(conn, installation_id, repo.id, mark) is None:
        return UNCHANGED
    code_scan_store.reopen(conn, installation_id, repo.id, finding_id)
    records.record_action(conn, **actor, installation_id=installation_id, action="code_finding_reopened",
                          target=repo.full_name, after={"repository_id": int(repo.id), "fingerprint": mark})
    return CHANGED
