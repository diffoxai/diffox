"""Asking the diary to read a repository's history — its last `diary.BACKFILL_DAYS` days, the backfill — written once for both
consoles (2026-12-08, the API's diary write).

TODAY'S CONSOLE ASKS AS ITS PAGE IS READ, and the API with a write of its own: this keeps the
customer's side as it was — opening a repository the diary never read starts its read — and makes the API's reads ask for
nothing (`console_diary.read(request_backfill=None)`). Both call `request_history`, after deciding who may and which
repository (`console_diary.suggested`, or the API's door).

EACH READ OPENED LEAVES A ROW IN THE SETTINGS HISTORY (`records.record_action`, on the caller's connection, so it commits with
the read it records): `diary_backfill_requested`, naming the repository and the person whose visit or request opened it.
Before this, nothing said who had started one. A request that opens nothing — the history already read, being read, or
the account not on — writes no row; it is one per repository, as the backfill is.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from diffox.service import diary, diary_jobs, records


def request_history(conn: Any, *, installation_id: int, repository_id: int, repo: str, default_branch: str, actor: dict,
                    request: Optional[Callable[..., bool]] = None) -> bool:
    """Ask the diary to read `repo`'s history, for the person `actor` names (an `actions` row's actor columns); answers
    whether a read was opened. `request` is how it is asked, `diary_jobs.request_backfill` unless a caller hands its own
    (today's console takes one, so a test can hand a fake)."""
    asked = (request or diary_jobs.request_backfill)(conn, installation_id=installation_id, repository_id=repository_id,
                                                     repo=repo, default_branch=default_branch)
    if asked:
        records.record_action(conn, **actor, installation_id=installation_id, action="diary_backfill_requested",
                              target=repo, after={"repository_id": int(repository_id), "days": diary.BACKFILL_DAYS})
    return asked


def history_state(conn: Any, installation_id: int, repository_id: int) -> Optional[str]:
    """The state of the repository's history read (`diary_backfills.state`: `queued`, `running`, `done`, `stopped` or
    `failed`), or `None` where the diary was never asked to read it."""
    row = conn.execute("SELECT state FROM diary_backfills WHERE installation_id = %s AND repository_id = %s",
                       (installation_id, repository_id)).fetchone()
    return None if row is None else str(row[0])
