"""The repo diary's store: what is written, how a row is deduplicated, how a pending commit folds into the pull
request that owns it, and the sweep that forgets an uninstalled installation (spec §4.2, §5.2).

EVERY FUNCTION TAKES THE CALLER'S CONNECTION AND NONE OF THEM COMMITS. The queue claim that runs a diary job owns the
transaction, and its release commits WHAT THE JOB HAD WRITTEN BY THEN, whether it returned or raised: the worker settles
a failed claim on the same connection and keeps the handler's writes (`test_worker.py::
test_A_WRITE_THE_HANDLER_MADE_SURVIVES_THE_HANDLER_RAISING`). Only a process that is killed writes nothing. So a job that
fails half way keeps its first half, and what makes that safe is the jobs' own rule (`diary_jobs`): every GitHub read
before every diary-row write, so a retry repeats the reads and the upserts and the dedup below make its writes
duplicate nothing.

THE SUMMARY LEDGER (`summary_calls`) IS HERE TOO, and it is the one place that says whether a change was tried: `record_call`
writes it, `calls_of` reads it back for `diary_summary.settled`, and `backfill_calls` is what the ceilings count.

NOTHING HERE STORES CODE. A `Change` carries a title, logins, a git name, timestamps, counts and paths, and the paths
reach the database through `diary.kept_paths` and nowhere else. A count that was not measured is `None`, which the
database stores as NULL, never as 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional, Sequence

from diffox.service import diary, records, work_costs
from diffox.service.diary import KEPT_AFTER_UNINSTALL_DAYS, PENDING_FOLD_S
from diffox.service.diary_summary import Call
from diffox.service.identity import diary_summary_id

#: The states a backfill may end in; `queued` and `running` are written by `open_backfill` and `advance_backfill`.
_FINISHED = ("done", "failed", "stopped")
_DIARY_TABLES = ("changes", "releases", "diary_backfills", "diary_branches", "summary_calls")


@dataclass(frozen=True)
class Change:
    """One row of `changes`, as the recorder writes it. `areas` is not a field: it is derived from `paths`."""

    installation_id: int
    repository_id: int
    repo: str
    sha: str
    branch: str
    kind: str
    state: str
    source: str
    pr_number: Optional[int]
    pending_pr: Optional[int]
    title: Optional[str]
    author_login: Optional[str]
    author_name: Optional[str]
    author_is_bot: bool
    merged_by_login: Optional[str]
    occurred_at: datetime
    utc_offset: Optional[int]
    files_changed: Optional[int]
    additions: Optional[int]
    deletions: Optional[int]
    paths: Optional[tuple[str, ...]]
    change_kind: Optional[str]
    review_id: Optional[str]


@dataclass(frozen=True)
class Branches:
    """A repository's stored pair. `candidate` is the branch the last derivation named in place of `diary`, waiting for
    the next to agree (`diary_jobs.ensure_branches`); `None` when the last derivation named `diary`."""

    default: str
    diary: str
    derived_at: datetime
    candidate: Optional[str] = None


@dataclass(frozen=True)
class Backfill:
    installation_id: int
    repository_id: int
    repo: str
    state: str
    since: datetime
    cursor: Optional[str]
    chunks: int
    recorded: int


def _paths_and_areas(paths: Optional[Sequence[str]]) -> tuple[Optional[list[str]], Optional[list[str]]]:
    """The paths as kept and the areas they make; both `None` when no paths were read (unknown, not empty)."""
    if paths is None:
        return None, None
    kept = diary.kept_paths(paths)
    return list(kept), list(diary.areas_of(kept))


# --- installations --------------------------------------------------------------------


def installation_state(conn, installation_id: int) -> Optional[str]:
    """The installation's status; `None` for no row, or for one that has been uninstalled."""
    row = conn.execute(
        "SELECT status FROM installations WHERE installation_id = %s AND uninstalled_at IS NULL",
        (installation_id,),
    ).fetchone()
    return None if row is None else row[0]


# --- changes --------------------------------------------------------------------------

#: One row per (repository, commit). A pull request overwrites a commit and never the reverse; a commit overwrites
#: only a commit that is still pending. What a later stage wrote (the summary and its siblings, the classification)
#: survives a rewrite of the same kind of row and is dropped when the row changes kind, because it described the other
#: row. A measured column is not erased by a write that did not measure it, but only within one kind of row: a pull
#: request's totals and the merge commit's are different measurements and are never mixed.
_UPSERT_CHANGE = """
INSERT INTO changes (installation_id, repository_id, repo, sha, branch, kind, state, source, pr_number, pending_pr,
                     title, author_login, author_name, author_is_bot, merged_by_login, occurred_at, utc_offset,
                     files_changed, additions, deletions, paths, areas, change_kind, review_id)
VALUES (%(installation_id)s, %(repository_id)s, %(repo)s, %(sha)s, %(branch)s, %(kind)s, %(state)s, %(source)s,
        %(pr_number)s, %(pending_pr)s, %(title)s, %(author_login)s, %(author_name)s, %(author_is_bot)s,
        %(merged_by_login)s, %(occurred_at)s, %(utc_offset)s, %(files_changed)s, %(additions)s, %(deletions)s,
        %(paths)s, %(areas)s, %(change_kind)s, %(review_id)s)
ON CONFLICT (repository_id, sha) DO UPDATE SET
    installation_id = EXCLUDED.installation_id,
    repo            = EXCLUDED.repo,
    branch          = EXCLUDED.branch,
    kind            = EXCLUDED.kind,
    state           = EXCLUDED.state,
    pr_number       = EXCLUDED.pr_number,
    pending_pr      = EXCLUDED.pending_pr,
    title           = EXCLUDED.title,
    author_login    = EXCLUDED.author_login,
    author_name     = EXCLUDED.author_name,
    author_is_bot   = EXCLUDED.author_is_bot,
    merged_by_login = EXCLUDED.merged_by_login,
    occurred_at     = EXCLUDED.occurred_at,
    utc_offset      = EXCLUDED.utc_offset,
    files_changed   = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.files_changed, changes.files_changed) ELSE EXCLUDED.files_changed END,
    additions       = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.additions, changes.additions) ELSE EXCLUDED.additions END,
    deletions       = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.deletions, changes.deletions) ELSE EXCLUDED.deletions END,
    paths           = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.paths, changes.paths) ELSE EXCLUDED.paths END,
    areas           = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.areas, changes.areas) ELSE EXCLUDED.areas END,
    review_id       = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(EXCLUDED.review_id, changes.review_id) ELSE EXCLUDED.review_id END,
    source          = CASE WHEN changes.source = 'live' THEN 'live' ELSE EXCLUDED.source END,
    change_kind     = CASE WHEN changes.kind = EXCLUDED.kind
                           THEN COALESCE(changes.change_kind, EXCLUDED.change_kind)
                           ELSE EXCLUDED.change_kind END,
    summary          = CASE WHEN changes.kind = EXCLUDED.kind THEN changes.summary ELSE NULL END,
    summary_lang     = CASE WHEN changes.kind = EXCLUDED.kind THEN changes.summary_lang ELSE NULL END,
    summary_model    = CASE WHEN changes.kind = EXCLUDED.kind THEN changes.summary_model ELSE NULL END,
    summary_cost_usd = CASE WHEN changes.kind = EXCLUDED.kind THEN changes.summary_cost_usd ELSE NULL END
WHERE EXCLUDED.kind = 'pr' OR (changes.kind = 'commit' AND changes.state = 'pending')
"""


def write_change(conn, change: Change) -> bool:
    """Record a change. True when a row was inserted or overwritten, False when the dedup refused the write.

    A PULL REQUEST'S CHANGE ENDS ITS RELEASE ROLE: a diary-branch flip can make a release pull request a change, and the
    rewound backfill writes it as one, so its half of a release marker goes with it (`forget_release_pull`). A pull
    request is one role at a time (spec §4.1: "nothing is lost or doubled")."""
    if change.kind == "pr" and change.pr_number is not None:
        forget_release_pull(conn, change.repository_id, change.pr_number)
    paths, areas = _paths_and_areas(change.paths)
    params: dict[str, Any] = {
        "installation_id": change.installation_id, "repository_id": change.repository_id, "repo": change.repo,
        "sha": change.sha, "branch": change.branch, "kind": change.kind, "state": change.state,
        "source": change.source, "pr_number": change.pr_number, "pending_pr": change.pending_pr,
        "title": change.title, "author_login": change.author_login, "author_name": change.author_name,
        "author_is_bot": change.author_is_bot, "merged_by_login": change.merged_by_login,
        "occurred_at": change.occurred_at, "utc_offset": change.utc_offset,
        "files_changed": change.files_changed, "additions": change.additions, "deletions": change.deletions,
        "paths": paths, "areas": areas, "change_kind": change.change_kind, "review_id": change.review_id,
    }
    return conn.execute(_UPSERT_CHANGE, params).rowcount == 1


def known_shas(conn, repository_id: int, shas: Sequence[str], *, reached_at: Optional[datetime] = None) -> set[str]:
    """The shas of this repository already recorded as a change, or as a marker a release pull request wrote.

    A marker from a tag alone is not counted: it never hides a commit, so a tag pushed before its branch cannot
    swallow the tagged commit (spec §4.2).

    `reached_at` IS WHEN THE COMMIT REACHED THE BRANCH THE CALLER IS ASKING ABOUT, and it is the causal half of the
    release rule: a sha known ONLY through a release pull request's marker counts as known only when that release had
    merged by then (`merged_at <= reached_at`). A commit that reached a branch before the release merged was not
    brought by it, whatever order the two jobs ran in. A sha known as a change always counts. `None` keeps the plain
    answer: the default branch, where a release owns what lands whenever it lands, a live push whose time GitHub did
    not give, and a backfill, which cannot know when a commit reached a branch. A marker with no `merged_at` counts.
    """
    if not shas:
        return set()
    rows = conn.execute(
        "SELECT sha FROM changes WHERE repository_id = %(r)s AND sha = ANY(%(s)s) "
        "UNION "
        "SELECT sha FROM releases WHERE repository_id = %(r)s AND sha = ANY(%(s)s) AND pr_number IS NOT NULL "
        "AND (%(at)s::timestamptz IS NULL OR merged_at IS NULL OR merged_at <= %(at)s::timestamptz)",
        {"r": repository_id, "s": list(shas), "at": reached_at},
    ).fetchall()
    return {row[0] for row in rows}


def _delete_changes(conn, where: str, params: tuple) -> int:
    """THE ONE DELETE OF `changes`: the rows `where` selects go, and with each goes what the summary job recorded about it. Rows deleted.

    A ledger row outlives the change it described when only the row goes: the change comes back (a diary-branch flip makes a pull
    request a release and then a change again) without its sentence, and a ledger that says `ok` calls it settled for ever. So
    the ledger rows of the same `(repository_id, sha, row_kind)` go in the same statement, and so does the job that finished
    (`done`) in `webhook_deliveries`, whose id would otherwise make the queue refuse the change a second job. A job still
    waiting, held or failed is left where it is: a worker may hold it, and El atılacak shows the failed one. The change comes
    back, is summarised again and pays for it again, which is rare and accepted; what the calls cost is kept in `work_costs`."""
    gone = conn.execute(
        "WITH gone AS (DELETE FROM changes WHERE " + where + " RETURNING installation_id, repository_id, repo, sha, kind), "
        "led AS (DELETE FROM summary_calls s USING gone g WHERE s.repository_id = g.repository_id AND s.sha = g.sha "
        "        AND s.row_kind = g.kind "
        "        RETURNING s.call_id, s.installation_id, s.repository_id, g.repo, s.sha, s.cost_usd, s.key_owner, s.created_at, "
        "                  s.outcome), "
        # WHAT THE SENTENCE COST OUTLIVES THE LEDGER ROW (`work_costs`): the account paid for the calls, and the change
        # going does not unpay them. A skip and an error before the call carry neither a cost nor a key, and are not kept.
        "kept AS (" + work_costs.SUMMARIES + " FROM led l WHERE l.cost_usd IS NOT NULL OR l.key_owner IS NOT NULL "
        "         ON CONFLICT (kind, job_id) DO NOTHING) "
        "SELECT installation_id, repository_id, sha, kind FROM gone", params).fetchall()
    if gone:
        conn.execute("DELETE FROM webhook_deliveries WHERE state = 'done' AND delivery_id = ANY(%s)",
                     ([diary_summary_id(*row) for row in gone],))
    return len(gone)


def fold_pending(conn, repository_id: int, *, pr_number: int) -> int:
    """Delete the pending commits that named this pull request as their candidate owner: the pull request's own row
    describes them. Final commits and pending commits of another pull request stay."""
    return _delete_changes(
        conn, "repository_id = %s AND kind = 'commit' AND state = 'pending' AND pending_pr = %s", (repository_id, pr_number))


def pending_due(conn, repository_id: int, *, limit: int = 50) -> list[tuple[str, bool, str]]:
    """`(sha, has_paths, branch)` of the pending rows older than `PENDING_FOLD_S`, oldest first."""
    rows = conn.execute(
        "SELECT sha, paths IS NOT NULL, branch FROM changes "
        "WHERE repository_id = %s AND state = 'pending' AND created_at < now() - make_interval(secs => %s) "
        "ORDER BY created_at, change_id LIMIT %s",
        (repository_id, PENDING_FOLD_S, limit),
    ).fetchall()
    return [(row[0], row[1], row[2]) for row in rows]


def finalize_pending(conn, repository_id: int, shas: Sequence[str]) -> int:
    """Settle pending commits as changes of their own: nobody's pull request came for them."""
    if not shas:
        return 0
    return conn.execute(
        "UPDATE changes SET state = 'final', pending_pr = NULL "
        "WHERE repository_id = %s AND state = 'pending' AND sha = ANY(%s)",
        (repository_id, list(shas)),
    ).rowcount


def drop_pending(conn, repository_id: int, shas: Sequence[str]) -> int:
    """Delete pending commits that turned out not to be a change (a pull request or a release owns them)."""
    if not shas:
        return 0
    return _delete_changes(
        conn, "repository_id = %s AND kind = 'commit' AND state = 'pending' AND sha = ANY(%s)", (repository_id, list(shas)))


def fill_stats(
    conn,
    repository_id: int,
    sha: str,
    *,
    additions: Optional[int],
    deletions: Optional[int],
    files_changed: Optional[int],
    paths: Optional[Sequence[str]],
    change_kind: Optional[str] = None,
) -> int:
    """Write the measured counts and paths of a PENDING COMMIT whose diff was read after it was recorded; rows written.

    Only a pending commit takes them: the settle job reads GitHub unlocked, so a pull request may have taken the row
    meanwhile, and its own totals must not be replaced by the merge commit's (spec §4.2). Answers 0 then.
    A figure that was not measured stays what it was: `None` here never overwrites a count with NULL.
    `change_kind` is written with the stats it was derived from, by the caller, with the one rule a pull request's
    change gets (`diary.change_kind`); this does not derive it, so the rule has one copy.
    """
    kept, areas = _paths_and_areas(paths)
    return conn.execute(
        "UPDATE changes SET additions = COALESCE(%(add)s, additions), deletions = COALESCE(%(del)s, deletions), "
        "files_changed = COALESCE(%(f)s, files_changed), paths = COALESCE(%(p)s, paths), "
        "areas = COALESCE(%(a)s, areas), change_kind = COALESCE(%(k)s, change_kind) "
        "WHERE repository_id = %(r)s AND sha = %(s)s AND kind = 'commit' AND state = 'pending'",
        {"add": additions, "del": deletions, "f": files_changed, "p": kept, "a": areas, "k": change_kind,
         "r": repository_id, "s": sha},
    ).rowcount


def pending_subjects(conn, repository_id: int, shas: Sequence[str]) -> dict[str, tuple[Optional[str], Optional[str], Optional[str]]]:
    """`{sha: (title, author_login, author_name)}` of the pending commits among `shas`: what the kind of a commit is
    derived from besides the stats the settle reads."""
    if not shas:
        return {}
    rows = conn.execute(
        "SELECT sha, title, author_login, author_name FROM changes "
        "WHERE repository_id = %s AND kind = 'commit' AND state = 'pending' AND sha = ANY(%s)",
        (repository_id, list(shas)),
    ).fetchall()
    return {row[0]: (row[1], row[2], row[3]) for row in rows}


# --- releases -------------------------------------------------------------------------


def write_release(
    conn,
    *,
    installation_id: int,
    repository_id: int,
    sha: str,
    released_at: datetime,
    tag: Optional[str] = None,
    pr_number: Optional[int] = None,
    default_branch: Optional[str] = None,
    merged_at: Optional[datetime] = None,
) -> None:
    """Record a release marker. A tag and a release pull request at one commit are one marker, whichever came first.

    With `pr_number` it also removes a commit change at that sha when the release brought it: a release pull request's
    merge commit is a marker, never a change (spec §4.1), and the push that carried it may have been processed first.
    And it removes THE PULL REQUEST'S OWN CHANGE at that sha (`forget_pull_change`): a diary-branch flip can make a
    change a release, and one pull request is one role at a time.
    THE RULE IS CAUSAL. On the default branch the release owns the sha whenever it landed. On any other branch the
    change is removed only if it reached that branch at or after the release merged (`occurred_at >= merged_at`); a
    direct commit that was there BEFORE the release merged is a change of its own, and stays (a release whose merge
    commit is a direct commit on the diary branch). So `default_branch` and `merged_at` are required with
    `pr_number`; `merged_at` is the pull request's own and is kept from the first writer. A tag alone removes nothing,
    because a trunk-based repository's tagged direct commit stays a change.
    """
    if pr_number is not None and (default_branch is None or merged_at is None):
        raise ValueError("a release pull request names the default branch and its own merge time")
    conn.execute(
        "INSERT INTO releases (installation_id, repository_id, tag, sha, pr_number, released_at, merged_at) "
        "VALUES (%(i)s, %(r)s, %(tag)s, %(sha)s, %(pr)s, %(at)s, %(merged)s) "
        "ON CONFLICT (repository_id, sha) DO UPDATE SET "
        "installation_id = EXCLUDED.installation_id, "
        "tag = COALESCE(EXCLUDED.tag, releases.tag), "
        "pr_number = COALESCE(EXCLUDED.pr_number, releases.pr_number), "
        "merged_at = COALESCE(releases.merged_at, EXCLUDED.merged_at), "
        "released_at = LEAST(EXCLUDED.released_at, releases.released_at)",
        {"i": installation_id, "r": repository_id, "tag": tag, "sha": sha, "pr": pr_number, "at": released_at,
         "merged": merged_at},
    )
    if pr_number is not None:
        _delete_changes(conn, "repository_id = %s AND sha = %s AND kind = 'commit' AND (branch = %s OR occurred_at >= %s)",
                        (repository_id, sha, default_branch, merged_at))
        forget_pull_change(conn, repository_id, pr_number=pr_number, sha=sha)


def forget_pull_change(conn, repository_id: int, *, pr_number: int, sha: str) -> int:
    """Delete the pull request's own change at its merge commit, which its earlier role wrote: a flip made it a release
    or left its base untracked. Another pull request's row at the sha, and a commit change, are not this. Rows deleted."""
    return _delete_changes(conn, "repository_id = %s AND sha = %s AND kind = 'pr' AND pr_number = %s",
                           (repository_id, sha, pr_number))


def forget_release_pull(conn, repository_id: int, pr_number: int) -> int:
    """The pull request is no longer a release: `forget_tag`'s inverse. Its marker goes when no tag holds it; a tagged
    one stays the tag's own marker, without the pull request's number or its merge time (a tag-only marker has none).
    Rows touched."""
    dropped = conn.execute(
        "DELETE FROM releases WHERE repository_id = %s AND pr_number = %s AND tag IS NULL",
        (repository_id, pr_number),
    ).rowcount
    cleared = conn.execute(
        "UPDATE releases SET pr_number = NULL, merged_at = NULL WHERE repository_id = %s AND pr_number = %s",
        (repository_id, pr_number),
    ).rowcount
    return dropped + cleared


def forget_tag(conn, repository_id: int, tag: str) -> int:
    """A tag was deleted: clear it, and drop the marker when no release pull request holds it. Rows touched."""
    cleared = conn.execute(
        "UPDATE releases SET tag = NULL WHERE repository_id = %s AND tag = %s AND pr_number IS NOT NULL",
        (repository_id, tag),
    ).rowcount
    dropped = conn.execute(
        "DELETE FROM releases WHERE repository_id = %s AND tag = %s AND pr_number IS NULL",
        (repository_id, tag),
    ).rowcount
    return cleared + dropped


# --- branches -------------------------------------------------------------------------


def stored_branches(conn, repository_id: int) -> Optional[Branches]:
    row = conn.execute(
        "SELECT default_branch, diary_branch, derived_at, flip_candidate FROM diary_branches WHERE repository_id = %s",
        (repository_id,),
    ).fetchone()
    return None if row is None else Branches(default=row[0], diary=row[1], derived_at=row[2], candidate=row[3])


def store_branches(
    conn,
    *,
    installation_id: int,
    repository_id: int,
    default_branch: str,
    diary_branch: str,
    counted: Optional[int],
    candidate: Optional[str] = None,
) -> Branches:
    """Store one derivation's answer, its flip candidate included: every derivation writes the whole row, so a
    derivation that names no candidate clears the last one."""
    row = conn.execute(
        "INSERT INTO diary_branches (repository_id, installation_id, default_branch, diary_branch, counted, derived_at, "
        "                            flip_candidate) "
        "VALUES (%(r)s, %(i)s, %(d)s, %(b)s, %(c)s, now(), %(f)s) "
        "ON CONFLICT (repository_id) DO UPDATE SET installation_id = EXCLUDED.installation_id, "
        "default_branch = EXCLUDED.default_branch, diary_branch = EXCLUDED.diary_branch, "
        "counted = EXCLUDED.counted, derived_at = EXCLUDED.derived_at, flip_candidate = EXCLUDED.flip_candidate "
        "RETURNING default_branch, diary_branch, derived_at, flip_candidate",
        {"r": repository_id, "i": installation_id, "d": default_branch, "b": diary_branch, "c": counted,
         "f": candidate},
    ).fetchone()
    return Branches(default=row[0], diary=row[1], derived_at=row[2], candidate=row[3])


# --- backfills ------------------------------------------------------------------------


def move_repository_rows(conn, installation_id: int, repository_id: int) -> int:
    """Move a repository's diary rows to whichever installation now holds it, live or not (a tenancy decision); rows moved.

    A reinstall gives the repository a new installation id: the upsert cannot move a final commit row, and the sweep
    of the old installation would otherwise delete it.
    """
    moved = 0
    for table in ("changes", "releases", "diary_branches", "summary_calls"):
        # The table name is from the tuple above and never from a caller; DML takes no parameter for it.
        moved += conn.execute(
            f"UPDATE {table} SET installation_id = %(i)s "
            "WHERE repository_id = %(r)s AND installation_id <> %(i)s",
            {"i": installation_id, "r": repository_id},
        ).rowcount
    return moved


def open_backfill(conn, *, installation_id: int, repository_id: int, repo: str, since: datetime) -> bool:
    """Queue the repository's backfill; True when a row was added, False when one was already there.

    First it moves the repository's rows held under another installation id to this one (`move_repository_rows`).
    """
    move_repository_rows(conn, installation_id, repository_id)
    return conn.execute(
        "INSERT INTO diary_backfills (installation_id, repository_id, repo, state, since, cursor, chunks, recorded) "
        "VALUES (%s, %s, %s, 'queued', %s, NULL, 0, 0) ON CONFLICT DO NOTHING",
        (installation_id, repository_id, repo, since),
    ).rowcount == 1


def backfill_of(conn, installation_id: int, repository_id: int) -> Optional[Backfill]:
    """The repository's backfill row, locked for this transaction."""
    row = conn.execute(
        "SELECT installation_id, repository_id, repo, state, since, cursor, chunks, recorded "
        "FROM diary_backfills WHERE installation_id = %s AND repository_id = %s FOR UPDATE",
        (installation_id, repository_id),
    ).fetchone()
    return None if row is None else Backfill(*row)


def backfill_state(conn, installation_id: int, repository_id: int) -> Optional[str]:
    """The backfill's state, read WITHOUT the row lock: `None` when there is no row. For a caller that must answer
    "is there anything to run" before it takes locks in the order the live jobs take them (see `diary_jobs`)."""
    row = conn.execute(
        "SELECT state FROM diary_backfills WHERE installation_id = %s AND repository_id = %s",
        (installation_id, repository_id),
    ).fetchone()
    return None if row is None else row[0]


def stopped_backfills(conn) -> list[tuple[int, int, str, int]]:
    """`(installation_id, repository_id, repo, chunks)` of every backfill a block or an uninstall stopped, oldest
    installation first: `stopped` with NO error. One stopped with a reason (`diary_jobs.REPOSITORY_UNREACHABLE`) is not
    here, because it would answer 404 again every hour. `failed` is not here either: it spent its attempts and its
    rate is a measurement (spec §9)."""
    return [tuple(row) for row in conn.execute(
        "SELECT installation_id, repository_id, repo, chunks FROM diary_backfills "
        "WHERE state = 'stopped' AND error IS NULL "
        "ORDER BY installation_id, repository_id").fetchall()]


def advance_backfill(conn, installation_id: int, repository_id: int, *, cursor: str, recorded: int) -> int:
    """One chunk is done: remember where it got to, mark the run `running`, and answer the new `chunks`."""
    row = conn.execute(
        "UPDATE diary_backfills SET cursor = %s, recorded = %s, state = 'running', chunks = chunks + 1 "
        "WHERE installation_id = %s AND repository_id = %s RETURNING chunks",
        (cursor, recorded, installation_id, repository_id),
    ).fetchone()
    if row is None:
        raise LookupError(f"no backfill for installation {installation_id}, repository {repository_id}")
    return row[0]


def finish_backfill(
    conn,
    installation_id: int,
    repository_id: int,
    *,
    state: str,
    recorded: int,
    cut: bool = False,
    error: Optional[str] = None,
) -> None:
    """End the run. A finished history has no cursor; a failed or stopped run keeps the one it stopped at."""
    if state not in _FINISHED:
        raise ValueError(f"a backfill ends as one of {_FINISHED}, not {state!r}")
    done = conn.execute(
        "UPDATE diary_backfills SET state = %(state)s, recorded = %(recorded)s, cut = %(cut)s, error = %(error)s, "
        "finished_at = now(), cursor = CASE WHEN %(state)s = 'done' THEN NULL ELSE cursor END "
        "WHERE installation_id = %(i)s AND repository_id = %(r)s",
        {"state": state, "recorded": recorded, "cut": cut, "error": error,
         "i": installation_id, "r": repository_id},
    ).rowcount
    if done != 1:
        raise LookupError(f"no backfill for installation {installation_id}, repository {repository_id}")


def reopen_backfill(conn, installation_id: int, repository_id: int, *, since: datetime) -> Optional[int]:
    """Rewind the backfill after a diary-branch flip. The next chunk's id when a finished run was queued again;
    None when the run is queued or running (its own chain reads the rewound cursor next) or there is no run."""
    row = conn.execute(
        "SELECT state FROM diary_backfills WHERE installation_id = %s AND repository_id = %s FOR UPDATE",
        (installation_id, repository_id),
    ).fetchone()
    if row is None:
        return None
    finished = row[0] in _FINISHED
    chunks = conn.execute(
        "UPDATE diary_backfills SET cursor = NULL, since = %(since)s, recorded = 0, cut = false, error = NULL, "
        "finished_at = NULL, "
        "state = CASE WHEN %(finished)s THEN 'queued' ELSE state END, "
        "chunks = CASE WHEN %(finished)s THEN chunks + 1 ELSE chunks END "
        "WHERE installation_id = %(i)s AND repository_id = %(r)s RETURNING chunks",
        {"since": since, "finished": finished, "i": installation_id, "r": repository_id},
    ).fetchone()[0]
    return chunks if finished else None


# --- reviews and retention ------------------------------------------------------------


def latest_review_id(conn, installation_id: int, repo: str, pr: int) -> Optional[str]:
    """The newest completed review of the pull request; `None` when it was never reviewed to the end. Two reviews
    stamped at one instant (one transaction's `now()`) are told apart by their id, so the answer is the same on every
    read and not the order the rows happened to be scanned in."""
    row = conn.execute(
        "SELECT review_id FROM reviews WHERE installation_id = %s AND repo = %s AND pr = %s AND completed "
        "ORDER BY created_at DESC, review_id DESC LIMIT 1",
        (installation_id, repo, pr),
    ).fetchone()
    return None if row is None else row[0]


def forget_uninstalled_diary(conn, *, days: int = KEPT_AFTER_UNINSTALL_DAYS) -> int:
    """Delete the diary rows of installations uninstalled more than `days` days ago; the total deleted.

    It selects by the installation id a row carries NOW, and never touches a repository that a LIVE installation
    (`uninstalled_at IS NULL`) holds a row for in any diary table: a reinstall that has not yet moved every old row
    must not lose them to the sweep of the old installation.
    """
    live_repositories = " UNION ".join(
        f"SELECT repository_id FROM {table} WHERE installation_id IN "
        "(SELECT installation_id FROM installations WHERE uninstalled_at IS NULL)"
        for table in _DIARY_TABLES
    )
    total = 0
    for table in _DIARY_TABLES:
        # The table names are from the tuple above and never from a caller.
        total += conn.execute(
            f"DELETE FROM {table} WHERE installation_id IN ("
            "SELECT installation_id FROM installations "
            "WHERE uninstalled_at < now() - make_interval(days => %s)) "
            f"AND repository_id NOT IN ({live_repositories})",
            (days,),
        ).rowcount
    return total


# --- the summary: what was tried, what a change still needs, and the one sentence ------------------------------------

_TARGET_COLUMNS = ("installation_id, repository_id, repo, sha, kind, pr_number, title, source, files_changed, additions, "
                   "deletions, author_is_bot, change_kind, state, summary IS NOT NULL")


@dataclass(frozen=True)
class Target:
    """One change a summary is about, as the job reads it: the row's own facts and nothing it was not given. `row_kind` is the
    row's `kind`; `has_summary` is whether a sentence is already stored. The counts stay `None` when they were not measured."""

    installation_id: int
    repository_id: int
    repo: str
    sha: str
    row_kind: str
    pr_number: Optional[int]
    title: Optional[str]
    source: str
    files_changed: Optional[int]
    additions: Optional[int]
    deletions: Optional[int]
    author_is_bot: bool
    change_kind: Optional[str]
    state: str
    has_summary: bool


def summary_target(conn, repository_id: int, sha: str, row_kind: str) -> Optional[Target]:
    """The change at this commit as the kind of row it is; `None` when the row is gone or became the other kind (a commit a
    pull request took over is a different change, and a job queued for the old one has nothing to write to)."""
    row = conn.execute(
        f"SELECT {_TARGET_COLUMNS} FROM changes WHERE repository_id = %s AND sha = %s AND kind = %s",
        (repository_id, sha, row_kind),
    ).fetchone()
    return None if row is None else Target(*row)


def calls_of(conn, repository_id: int, sha: str, row_kind: str) -> list[Call]:
    """The ledger of one change, in the order it was written: what `diary_summary.settled` reads."""
    return [Call(attempt=row[0], outcome=row[1], reason=row[2]) for row in conn.execute(
        "SELECT attempt, outcome, reason FROM summary_calls "
        "WHERE repository_id = %s AND sha = %s AND row_kind = %s ORDER BY call_id",
        (repository_id, sha, row_kind),
    ).fetchall()]


def record_call(
    conn,
    target: Target,
    *,
    attempt: int,
    outcome: str,
    reason: Optional[str] = None,
    model: Optional[str] = None,
    lang: Optional[str] = None,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    cost_usd: Optional[Any] = None,
    stop_reason: Optional[str] = None,
    seconds: Optional[float] = None,
    key_owner: Optional[str] = None,
) -> bool:
    """Write one ledger row; True when it was written, False when this change already has a row for this attempt (a retried
    job and a redelivered one are the same row, and a second `error` row, attempt -1, finds the first). A figure that was not
    measured stays `None`: it is stored as NULL, never as 0. `key_owner` is whose key a call that was sent went out on
    (`records.KEY_OWNER_CUSTOMER`, or `None` for the worker's own and for a row that sent nothing)."""
    return conn.execute(
        "INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, reason, model, "
        "                           lang, input_tokens, output_tokens, cost_usd, stop_reason, seconds, key_owner) "
        "VALUES (%(i)s, %(r)s, %(sha)s, %(k)s, %(src)s, %(a)s, %(o)s, %(why)s, %(m)s, %(l)s, %(in)s, %(out)s, %(c)s, "
        "        %(stop)s, %(s)s, %(owner)s) "
        "ON CONFLICT (repository_id, sha, row_kind, attempt) DO NOTHING",
        {"i": target.installation_id, "r": target.repository_id, "sha": target.sha, "k": target.row_kind,
         "src": target.source, "a": attempt, "o": outcome, "why": reason, "m": model, "l": lang, "in": input_tokens,
         "out": output_tokens, "c": cost_usd, "stop": stop_reason, "s": seconds, "owner": key_owner},
    ).rowcount == 1


def recorded_costs(conn, target: Target) -> list:
    """The cost of every model call the ledger holds for this change (attempt 1 and up; a skip and the `error` row are no call), in
    the order written. A call whose cost nobody measured is `None`, never 0, so a total over them can say it is not a total."""
    return [row[0] for row in conn.execute(
        "SELECT cost_usd FROM summary_calls WHERE repository_id = %s AND sha = %s AND row_kind = %s AND attempt >= 1 "
        "ORDER BY call_id",
        (target.repository_id, target.sha, target.row_kind),
    ).fetchall()]


def backfill_calls(conn, installation_id: int, repository_id: int) -> tuple[int, int]:
    """`(in this repository, in this installation)`: the backfill rows that carry input tokens, which is what the ceilings count
    (spec §5.4). An `error` or `refused` row made no call and a skip never did, so none has tokens. A call that died after its
    stream opened and was measured by nothing is an `invalid` row with no tokens: possibly billed, NOT counted here (the
    per-change bound `diary.SUMMARY_CALLS` still holds for it). The repository's count is the installation's rows of that
    repository, so the first is never larger than the second."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE repository_id = %s), count(*) FROM summary_calls "
        "WHERE installation_id = %s AND source = 'backfill' AND input_tokens IS NOT NULL",
        (repository_id, installation_id),
    ).fetchone()
    return row[0], row[1]


def write_summary(conn, target: Target, *, summary: str, kind: str, lang: str, model: str, cost_usd: Optional[Any]) -> int:
    """Store the one sentence; rows written (1, or 0 when it was not written).

    A row takes it ONCE, and only as the kind of row it was read as: a second write finds a summary there, and a row that
    became another kind in between (`target.row_kind` against `kind`) is a different change. A FINAL row only, and NEVER
    AN `auto` ROW: an automatic change is not described, so a reply that raced the classification does not overwrite it.
    `change_kind` is the model's, written with the sentence it came with."""
    return conn.execute(
        "UPDATE changes SET summary = %(summary)s, summary_lang = %(lang)s, summary_model = %(model)s, "
        "summary_cost_usd = %(cost)s, change_kind = %(kind)s "
        "WHERE repository_id = %(r)s AND sha = %(sha)s AND kind = %(row_kind)s AND state = 'final' "
        "AND summary IS NULL AND change_kind IS DISTINCT FROM 'auto'",
        {"summary": summary, "lang": lang, "model": model, "cost": cost_usd, "kind": kind,
         "r": target.repository_id, "sha": target.sha, "row_kind": target.row_kind},
    ).rowcount


#: A page of candidates `unsummarised` reads before it asks which are already queued.
_PAGE = 100


def unsummarised(conn, installation_id: int, *, limit: int) -> list[Target]:
    """The changes of this installation that still want a summary, newest first, at most `limit`: final, not automatic (not a
    bot's, not classified `auto`), no sentence, NO LEDGER ROW AT ALL (a change that was tried or skipped has a story already,
    and an `error` is the job's own retry to make), and no summary delivery in `webhook_deliveries` in any state (a tick
    must not offer again what it queued). The delivery id is `identity.diary_summary_id`'s, so the candidates are read in pages
    and the queued ones are dropped in Python rather than by a copy of the format in this SQL (the one copy outside Python is
    the production read query's, pinned by its test)."""
    found: list[Target] = []
    offset = 0
    while len(found) < limit:
        rows = conn.execute(
            f"SELECT {_TARGET_COLUMNS} FROM changes c "
            "WHERE c.installation_id = %s AND c.state = 'final' AND c.summary IS NULL AND NOT c.author_is_bot "
            "AND c.change_kind IS DISTINCT FROM 'auto' "
            "AND NOT EXISTS (SELECT 1 FROM summary_calls s WHERE s.repository_id = c.repository_id "
            "                AND s.sha = c.sha AND s.row_kind = c.kind) "
            "ORDER BY c.occurred_at DESC, c.change_id DESC LIMIT %s OFFSET %s",
            (installation_id, _PAGE, offset),
        ).fetchall()
        if not rows:
            break
        offset += len(rows)
        targets = [Target(*row) for row in rows]
        ids = {t: diary_summary_id(t.installation_id, t.repository_id, t.sha, t.row_kind) for t in targets}
        queued = {row[0] for row in conn.execute(
            "SELECT delivery_id FROM webhook_deliveries WHERE delivery_id = ANY(%s)", (list(ids.values()),)).fetchall()}
        found.extend(t for t in targets if ids[t] not in queued)
    return found[:limit]


def installation_awaiting_summaries(conn) -> Optional[int]:
    """The lowest id of an `allowed`, installed account with at least one change `unsummarised` would return; `None` when
    there is none. A `pending` or `blocked` account is never named: its changes are skipped by the gate when they are read,
    and a catch-up must not spend a tick on an account the gate will refuse.

    🔴 NOR AN ACCOUNT THAT WAITS FOR ITS OWN ANTHROPIC KEY (step 6 of the own-key program; the one gate, `records.held_back`).
    Its changes are
    neither queued nor skipped while it waits (`diary_summary.WAITS_FOR_KEY`), so they stay `unsummarised` — and this is the
    LOWEST id that has any, so an account that never adds a key would be named every hour and every account above it would
    never be caught up. It is named again the hour after it stores one."""
    for (installation_id,) in conn.execute(
        "SELECT i.installation_id FROM installations i WHERE i.status = 'allowed' AND i.uninstalled_at IS NULL "
        "AND EXISTS (SELECT 1 FROM changes c WHERE c.installation_id = i.installation_id AND c.state = 'final' "
        "            AND c.summary IS NULL) "
        "ORDER BY i.installation_id",
    ).fetchall():
        if records.held_back(conn, installation_id) is not None:
            continue
        if unsummarised(conn, installation_id, limit=1):
            return installation_id
    return None
