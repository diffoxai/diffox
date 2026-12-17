"""The repo diary's worker side: the jobs that read GitHub and write the diary's rows (spec §4.1, §4.2).

A PUSH, A MERGED PULL REQUEST AND A SETTLE. A push records the commits nobody's pull request owns, as `pending`; a
merged pull request records one change (or a release marker) at its merge commit and folds the pending commits that
were racing it; `diary.PENDING_FOLD_S` after a push the settle looks again and makes the rest final. The wait
exists because GitHub links a commit to its pull request a little after the push that carries it.

EVERY READ OF GITHUB COMES BEFORE EVERY DIARY-ROW WRITE in a job. `queue.Later` and `GitHubError` leave a claim that
retries the whole job, and a retry that finds its commits already written would skip them as known and never queue
their settle. (Moving a reinstalled repository's rows and storing a re-derived branch pair come before later reads;
that is harmless, because a retry finds them done and repeats nothing. The one other exception is the backfill's pull
request phase: `record_merged_pull` may read a pull request's cut file list between two pull requests' writes, which is
harmless there because a pull request's row is written identically on a retry and the chunk's count advances only at
its end.)

LOCK ORDER. Every job takes `diary_branches` (the upsert in `ensure_branches`) BEFORE the `diary_backfills` row lock
(`reopen_backfill` in a flip, `backfill_of` in a chunk). A chunk that locked its row first and derived after would
deadlock against a live job's flip, which is why `backfill_chunk` derives the branches first and locks afterwards.

THE JOURNAL. Each job ends with one line naming its counts (`diffox: diary push acme/widgets@dev: 3 commits, 1 already
recorded, 1 of merged pull requests, 1 pending`), so "nothing to record" and "the job never ran" stay separable from
the log alone.

THE BACKFILL. When an installation is admitted (or gains repositories) `start` opens a backfill for each repository, and
a chain of chunk jobs fills the last `diary.BACKFILL_DAYS` days: merged pull requests first, then the commits of the
diary branch and of the default branch, then the tags. A chunk reads one page of `diary.BACKFILL_CHUNK`, writes it,
remembers where it got to in the row's cursor and queues the next chunk by its number (`diary_backfill_id`).

NOTHING HERE COMMITS. The queue claim that runs a job owns the transaction, and keeps what a job wrote before it raised
(see `diary_store`).
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

from psycopg.pq import TransactionStatus

from diffox.service import diary, diary_store, github, queue, records
from diffox.service.diary_store import Branches, Change
from diffox.service.identity import (
    PushedCommit,
    PushTarget,
    diary_backfill_id,
    diary_settle_id,
    push_from_body,
    target_from_body,
)
from diffox.service.queue import Delivery
from diffox.service.states import (
    KIND_DIARY_BACKFILL,
    KIND_DIARY_PR,
    KIND_DIARY_PUSH,
    KIND_DIARY_SETTLE,
    KIND_DIARY_START,
    KIND_DIARY_SUMMARY,
    STATE_PENDING,
)
from diffox.service.verify import _field
from diffox.service.worker import WorkerError

if TYPE_CHECKING:  # pragma: no cover - import-time only; the summary job imports this module, so this one imports it late
    from diffox.service.diary_summary_job import Summariser

#: GitHub lists at most this many commits in a push event's `commits`. A push that carries this many may have carried
#: more; the older ones are not in the payload and are not recorded (spec §4.2).
PUSH_COMMITS_LISTED = 2048

#: What `record_merged_pull` answers besides a role, for a pull request that was merged with no merge commit: there is
#: no sha to key a row on, so nothing is written (`changes.sha` and `releases.sha` are NOT NULL).
NO_MERGE_COMMIT = "no_merge_commit"

_HANDLED = (KIND_DIARY_PR, KIND_DIARY_PUSH, KIND_DIARY_SETTLE, KIND_DIARY_START, KIND_DIARY_BACKFILL,
            KIND_DIARY_SUMMARY)

#: The backfill phases in the order a chunk chain visits them. A cursor names the phase it stopped in.
PHASES = ("prs", "commits:diary", "commits:default", "tags")

#: The states of a backfill row that still have chunks to run; the others (`done`, `failed`, `stopped`) are finished
#: and a late chunk must not move them.
_LIVE_BACKFILL = ("queued", "running")

#: The `error` of a backfill `stopped` because GitHub answered 404: the repository was removed from the App, deleted or
#: transferred. A reason and not a failure (spec §9's failure rate reads `failed`), and the hourly resume leaves it.
REPOSITORY_UNREACHABLE = "repository not reachable"


@dataclass(frozen=True)
class Cursor:
    """Where a backfill stopped: the phase it is in and GitHub's cursor within that phase's listing. It is kept in the
    `diary_backfills.cursor` column as text, and a missing one is the start of the first phase. `cut` rides with it: a
    counting phase that reached the ceiling with something left unread says so here, because the run goes on to the
    tags and only its last chunk can finish the row."""

    phase: str
    after: Optional[str]
    cut: bool = False

    def dumps(self) -> str:
        return json.dumps({"phase": self.phase, "after": self.after, "cut": self.cut}, separators=(",", ":"))

    @staticmethod
    def loads(text: Optional[str]) -> "Cursor":
        if text is None:
            return Cursor(PHASES[0], None)
        try:
            body = json.loads(text)
            phase, after, cut = body["phase"], body["after"], body["cut"]
        except (ValueError, KeyError, TypeError):
            raise ValueError("a backfill cursor is not one") from None
        if phase not in PHASES or not (after is None or isinstance(after, str)) or not isinstance(cut, bool):
            raise ValueError("a backfill cursor names a phase or a position this code does not know")
        return Cursor(phase, after, cut)


def _say(text: str) -> None:
    print(f"diffox: {text}", flush=True)


def _queue_failed(exc: BaseException, where: str, what: str) -> None:
    """THE JOURNAL LINE of a summary queue that failed, on stderr, by the exception's CLASS and never its message (a message can
    carry a row's text). `where` is the repository, `what` the sha or `catch-up`."""
    print(f"diffox: diary summary queue FAILED ({type(exc).__name__}) {where} {what}", file=sys.stderr, flush=True)


def _queue_summary(conn, *, installation_id: int, repository_id: int, repo: str, sha: str, row_kind: str) -> bool:
    """THE HOOK every place a change becomes final calls, after the row is written and in the same transaction: the change's
    summary job is queued, or its skip is written (`diary_summary_job.queue_summary`). It reads the database and nothing
    else, so a hook can never cost a GitHub call or spend a retry. Imported late because the summary job imports this module.

    A SUMMARY MUST NEVER BLOCK RECORDING. The call runs in a savepoint of the job's own transaction, and any exception is a journal
    line and `False`: the change row stays written, and with no ledger row and no delivery it is offered again by the hourly
    catch-up (`queue_summary_catch_up`). THAT BACKSTOP HOLDS ONLY FOR AN `allowed` INSTALLATION WHOSE ROW WAS RECORDED: a pending
    installation's rows wait for admission's catch-up, and a row never recorded is not a summary's to repair. `repo` is for the journal.

    AN ACCOUNT WITH NO KEY OF ITS OWN (step 6 of the own-key program) is never summarised on the operator's key: its change is
    recorded and its summary waits (`diary_summary.WAITS_FOR_KEY`)."""
    from diffox.service import diary_summary_job as summary  # noqa: PLC0415
    try:
        with conn.transaction():
            return summary.queue_summary(conn, installation_id=installation_id, repository_id=repository_id, sha=sha,
                                         row_kind=row_kind)
    except Exception as exc:  # noqa: BLE001 - recording the change is this job's work and the summary is not
        _queue_failed(exc, repo, sha)
        return False


def _refusal(conn, installation_id: int, *, pending_ok: bool) -> Optional[str]:
    """THE ONE STATUS GATE of the diary's jobs: `None` when the diary works for the installation, else how the journal
    names why not (`not installed` for no row or an uninstalled one, else the status). Live jobs record for a `pending`
    installation (`pending_ok`); a start and a backfill do not (spec §5.4). What a refused job does about it is each
    caller's: return, mark a backfill stopped, or say so."""
    state = diary_store.installation_state(conn, installation_id)
    if state == "allowed" or (state == "pending" and pending_ok):
        return None
    return "not installed" if state is None else state


# --- the entry --------------------------------------------------------------------------


def run(conn, delivery: Delivery, *, token_for: Callable[[int], str], gh: Any = github,
        summariser: "Optional[Summariser]" = None) -> None:
    """Run one diary job. A rate limit becomes `queue.Later` with GitHub's own wait; any other failure propagates.

    A change of an account with no Anthropic key of its own is recorded and its summary waits for the key (step 6 of the own-key
    program).

    `summariser` is the summary job's way to a model and is read by that kind alone; a summary job handed none is `WorkerError`,
    because a job that could not call a model must fail where it is named and not be released `done`.

    A kind that is not handled here raises `WorkerError` naming it, and never returns quietly: a delivery released
    `done` without having been read is a record that says "nothing was wrong".
    """
    if delivery.kind not in _HANDLED:
        raise WorkerError(f"delivery {delivery.delivery_id} is a {delivery.kind} job, which this worker does not handle")
    try:
        if delivery.kind == KIND_DIARY_PR:
            _pull_request_job(conn, delivery, token_for, gh)
        elif delivery.kind == KIND_DIARY_PUSH:
            _push_job(conn, delivery, token_for, gh)
        elif delivery.kind == KIND_DIARY_SETTLE:
            _settle_job(conn, delivery, token_for, gh)
        elif delivery.kind == KIND_DIARY_START:
            _start_job(conn, delivery, token_for, gh)
        elif delivery.kind == KIND_DIARY_SUMMARY:
            _summary_job(conn, delivery, token_for, gh, summariser)
        else:
            _backfill_job(conn, delivery, token_for, gh)
    except github.RateLimited as exc:
        wait = exc.retry_after_s if exc.retry_after_s is not None else diary.RATE_LIMIT_FALLBACK_S
        # The reason names the status and not the exception text, which carries the request's path.
        raise queue.Later(wait, f"GitHub rate limit: status {exc.status}") from None
    except queue.Later:
        # A wait a job asked for itself (the budget reserve) spends no attempt, so it is never a last one that failed.
        raise
    except Exception as exc:
        if delivery.kind == KIND_DIARY_BACKFILL and delivery.attempts >= queue.MAX_ATTEMPTS:
            _mark_backfill_failed(conn, delivery, exc)
        elif delivery.kind == KIND_DIARY_SUMMARY and delivery.attempts >= queue.MAX_ATTEMPTS:
            _mark_summary_failed(conn, delivery, exc)
        raise


def _admit(conn, installation_id: int, repository_id: int, token_for: Callable[[int], str], what: str) -> Optional[str]:
    """The installation's token when the diary records for it, else `None` after a journal line.

    The status is read first and the token is minted after: an installation that is gone or blocked must cost no
    GitHub call. The repository's rows are moved to this installation next (`move_repository_rows`), which is how a
    reinstalled repository's older rows follow it.
    """
    why = _refusal(conn, installation_id, pending_ok=True)
    if why is not None:
        _say(f"diary {what}: installation {installation_id} is {why}, nothing recorded")
        return None
    diary_store.move_repository_rows(conn, installation_id, repository_id)
    return token_for(installation_id)


def _default_of(conn, repository_id: int, named: Optional[str], what: str) -> str:
    """The default branch the payload named, else the one stored. A job that can learn neither fails loudly."""
    if named:
        return named
    stored = diary_store.stored_branches(conn, repository_id)
    if stored is None:
        raise WorkerError(f"diary {what} names no default branch and the repository has none stored")
    return stored.default


# --- which branch -----------------------------------------------------------------------


def _ensure_stored_first(conn, *, installation_id: int, repository_id: int, repo: str, named: str, token: str,
                         gh: Any) -> Branches:
    """`ensure_branches` for a job queued EARLIER than now (a settle, a backfill chunk): THE STORED DEFAULT WINS over the
    one frozen in its body, so a job queued before a rename of the default branch cannot flip the stored pair back to
    the old name (and, when the diary branch is the default, rewind a running backfill again and again). The body's
    default is used only when nothing is stored yet. A live job's payload is current and passes through `_default_of`."""
    stored = diary_store.stored_branches(conn, repository_id)
    return ensure_branches(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                           default_branch=stored.default if stored is not None else named, token=token, gh=gh)


def ensure_branches(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, token: str,
                    gh: Any = github) -> Branches:
    """The repository's default and diary branches, derived again when the stored row is missing, older than
    `BRANCH_TTL_S`, or was derived for another default branch.

    The diary branch is the base with the most merged pull requests of the last `BACKFILL_DAYS` days, counted a
    hundred to a page for at most `diary.BRANCH_PAGES` pages, by the slim listing (`github.merged_pull_bases`: a
    number, a base and two times per pull request). A cut count is a floor, and the journal says so.

    A RE-DERIVATION THAT GITHUB FAILS KEEPS THE STORED DIARY BRANCH, with a journal line, and stores nothing, so the
    next job asks again: it runs inside the first job of the repository each day, and a GraphQL timeout there would
    fail every diary job of the repository until their attempts ran out, the pushes with them. The default branch is
    the one the caller named, which is GitHub's own fact and not derived (a rename the payload just reported is
    tracked). A rate limit is not absorbed (it becomes `Later`), and a first derivation has no pair to keep and raises.

    A FLIP NEEDS TWO DERIVATIONS IN A ROW TO AGREE. A flip re-reads the repository's ninety days (`_flip`), and a count
    near a tie can lead one way one day and the other the next. So a winner that is not the stored diary branch is
    stored as the row's `flip_candidate` and the stored branch kept; the next derivation that names the same winner
    flips, and one that names the stored branch, or another winner, clears or replaces the candidate. A first
    derivation has nothing to flip from and stores its winner.
    """
    stored = diary_store.stored_branches(conn, repository_id)
    if stored is not None and stored.default == default_branch:
        age = (datetime.now(timezone.utc) - stored.derived_at).total_seconds()
        if age < diary.BRANCH_TTL_S:
            return stored
    try:
        counts, cut = _count_bases(repo, token, gh)
    except github.RateLimited:
        raise
    except (github.GitHubError, OSError) as exc:  # OSError: a transport failure `github.request` does not wrap
        if stored is None:
            raise
        kept = stored if stored.default == default_branch else replace(stored, default=default_branch)
        _say(f"diary branches {repo}: derivation failed ({type(exc).__name__}), keeping {kept.diary}/{kept.default}")
        return kept
    if cut:
        _say(f"diary branches {repo}: count cut at {diary.BRANCH_PAGES} pages, counted is a floor")
    winner = diary.diary_branch(counts, default_branch)
    if stored is None or winner == stored.diary or winner == stored.candidate:
        keep, candidate = winner, None
    else:
        keep, candidate = stored.diary, winner
        _say(f"diary branches {repo}: {winner} leads {stored.diary}, kept until the next derivation agrees")
    derived = diary_store.store_branches(
        conn, installation_id=installation_id, repository_id=repository_id, default_branch=default_branch,
        diary_branch=keep, counted=sum(counts.values()), candidate=candidate)
    if stored is not None and stored.diary != derived.diary:
        _flip(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
              default_branch=default_branch, before=stored.diary, after=derived.diary)
    return derived


def _count_bases(repo: str, token: str, gh: Any) -> tuple[dict[str, int], bool]:
    """`({base: merged pull requests}, cut)` over the window, a hundred to a page for at most `diary.BRANCH_PAGES`."""
    since = _window_start()
    counts: dict[str, int] = {}
    cursor: Optional[str] = None
    pages = 0
    while True:
        page = gh.merged_pull_bases(token, repo, since=since, after=cursor, first=100)
        pages += 1
        for pull in page.items:
            counts[pull.base_ref] = counts.get(pull.base_ref, 0) + 1
        if page.next_cursor is None:
            return counts, False
        if pages >= diary.BRANCH_PAGES:
            return counts, True
        cursor = page.next_cursor


def _flip(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, before: str,
          after: str) -> None:
    """The diary branch moved (spec §4.1): the pull requests' roles changed with it, so the repository's ninety days
    are read again from the first phase. A finished backfill is queued again; one still running reads its rewound
    cursor in its own next chunk; a repository with no backfill has nothing to rewind."""
    chunk, queued = _rewind_and_queue(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                                      default_branch=default_branch)
    if chunk is not None:
        outcome = "backfill queued again" if queued else f"backfill rewound, but chunk {chunk} was already queued"
    elif diary_store.backfill_state(conn, installation_id, repository_id) is None:
        # `reopen_backfill` answers None for no row and for a row still running; the row lock it took, if there is
        # one, is held, so this read agrees with it.
        outcome = "no backfill to rewind"
    else:
        outcome = "backfill rewound"
    _say(f"diary branches {repo}: diary branch moved from {before} to {after}, {outcome}")


def _rewind_and_queue(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str,
                      ) -> tuple[Optional[int], bool]:
    """THE ONE WAY A FINISHED BACKFILL IS RUN AGAIN: rewind its row to the first phase over a fresh window, and, when
    that queued the run again, queue its next chunk. Answers `(chunk, queued)`: `chunk` is the next chunk's number, or
    `None` when the row was running or queued already (its own chain reads the rewound cursor next) or there is no
    row; `queued` is whether the chunk's job row was written (False for `None`, and for a chunk already queued). A
    diary-branch flip (`_flip`) and the hourly resume of a stopped backfill (`resume_stopped_backfills`) both come
    here, so the two cannot disagree about what "again" means."""
    chunk = diary_store.reopen_backfill(conn, installation_id, repository_id, since=_window_start())
    if chunk is None:
        return None, False
    return chunk, _queue_chunk(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                               default_branch=default_branch, chunk=chunk)


def _window_start() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=diary.BACKFILL_DAYS)


# --- a merged pull request --------------------------------------------------------------


def record_merged_pull(conn, *, installation_id: int, repository_id: int, repo: str, pull: github.MergedPull,
                       branches: Branches, token: str, source: str, gh: Any = github) -> str:
    """Record one merged pull request by its role: `change`, `release` (a marker), or `ignore` (nothing written).
    `NO_MERGE_COMMIT` when it was merged with no merge commit, which also writes nothing. Answers what happened.

    ONE ROLE AT A TIME. A diary-branch flip changes roles and the rewound backfill comes back here, so writing a role
    removes what the other role wrote for the same pull request (`diary_store.write_release`, `write_change`), and
    `ignore` removes both: its old change and its old marker.

    A LIVE call (`source="live"`) ends with its journal line, the racing commits it folded included; a backfill's
    caller summarises its chunk instead."""
    role = diary.pull_request_role(base_ref=pull.base_ref, head_ref=pull.head_ref,
                                   cross_repository=pull.cross_repository, diary=branches.diary,
                                   default=branches.default)
    live = source == "live"
    if role == "ignore":
        removed = diary_store.forget_release_pull(conn, repository_id, pull.number)
        if pull.merge_commit_sha is not None:
            removed += diary_store.forget_pull_change(conn, repository_id, pr_number=pull.number,
                                                      sha=pull.merge_commit_sha)
        if live or removed:
            _say(f"diary pull request {repo}#{pull.number}: ignored, its base is not a tracked branch"
                 + (f", {removed} rows its earlier role wrote removed" if removed else ""))
        return role
    if pull.merge_commit_sha is None:
        _say(f"diary pull request {repo}#{pull.number}: merged with no merge commit, nothing written")
        return NO_MERGE_COMMIT
    if role == "release":
        diary_store.write_release(
            conn, installation_id=installation_id, repository_id=repository_id, sha=pull.merge_commit_sha,
            released_at=pull.merged_at, pr_number=pull.number, default_branch=branches.default,
            merged_at=pull.merged_at)
        if live:
            _say(f"diary pull request {repo}#{pull.number}: release marker written")
        return role
    paths = pull.paths if pull.paths_complete else gh.pull_request_paths(token, repo, pull.number)
    title = diary.subject_of(pull.title)
    automatic = diary.is_automatic(author_login=pull.author_login, author_name=None, files_changed=pull.changed_files)
    diary_store.write_change(conn, Change(
        installation_id=installation_id, repository_id=repository_id, repo=repo, sha=pull.merge_commit_sha,
        branch=pull.base_ref, kind="pr", state="final", source=source, pr_number=pull.number, pending_pr=None,
        title=title, author_login=pull.author_login, author_name=None,
        author_is_bot=diary.is_bot(pull.author_login), merged_by_login=pull.merged_by_login,
        occurred_at=pull.merged_at, utc_offset=pull.utc_offset, files_changed=pull.changed_files,
        additions=pull.additions, deletions=pull.deletions, paths=paths,
        change_kind=diary.change_kind(title, paths, automatic=automatic),
        review_id=diary_store.latest_review_id(conn, installation_id, repo, pull.number)))
    folded = diary_store.fold_pending(conn, repository_id, pr_number=pull.number)
    _queue_summary(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                   sha=pull.merge_commit_sha, row_kind="pr")
    if live:
        _say(f"diary pull request {repo}#{pull.number}: change written, {folded} racing commits folded")
    return role


def _pull_request_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any) -> None:
    target = target_from_body(delivery.event, delivery.body)
    if target is None or target.repository_id is None:
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary pull request and names none")
    token = _admit(conn, target.installation_id, target.repository_id, token_for, f"pull request {target.repo}#{target.pr}")
    if token is None:
        return
    named = _field(json.loads(delivery.body), "repository", "default_branch")
    default = _default_of(conn, target.repository_id, named if isinstance(named, str) else None,
                          f"pull request {target.repo}#{target.pr}")
    branches = ensure_branches(conn, installation_id=target.installation_id, repository_id=target.repository_id,
                               repo=target.repo, default_branch=default, token=token, gh=gh)
    pull = gh.merged_pull_request(token, target.repo, target.pr)
    if pull is None:
        # GitHub signed a payload that says merged and now denies it: not a rate limit, so it spends an attempt.
        raise WorkerError(f"GitHub does not list {target.repo}#{target.pr} as a merged pull request")
    record_merged_pull(conn, installation_id=target.installation_id, repository_id=target.repository_id,
                       repo=target.repo, pull=pull, branches=branches, token=token, source="live", gh=gh)


# --- a push -----------------------------------------------------------------------------


def _aware(stamp: Optional[str]) -> Optional[datetime]:
    """An ISO-8601 stamp as an aware instant; `None` when absent, unparseable or naive (a naive one has no instant)."""
    if not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _paths_of(stats: github.CommitStats) -> Optional[tuple[str, ...]]:
    """The paths a commit read gave, `None` when it gave no path and no count: nothing was measured, which is not an
    empty commit."""
    return stats.paths if stats.paths or stats.files_changed is not None else None


def _occurred_at(target: PushTarget, commit: PushedCommit) -> datetime:
    when = target.pushed_at or _aware(commit.timestamp)
    if when is None:
        raise WorkerError(f"push {target.repo}@{target.after[:7]} names no time for its commit {commit.sha[:7]}")
    return when


def _commit_kind(title: Optional[str], login: Optional[str], name: Optional[str],
                 stats: Optional[github.CommitStats]) -> str:
    """THE ONE KIND RULE of a commit change, for the push that writes it and the settle that fills its stats later.
    Without stats it is derived from the subject and the author alone."""
    paths = () if stats is None else (_paths_of(stats) or ())
    files = None if stats is None else stats.files_changed
    return diary.change_kind(title, paths, automatic=diary.is_automatic(
        author_login=login, author_name=name, files_changed=files))


def _pending_commit(target: PushTarget, branch: str, commit: PushedCommit, pulls,
                    stats: Optional[github.CommitStats], branches: Branches) -> Change:
    title = diary.subject_of(commit.message)
    login = commit.author_login or target.pusher_login
    paths = None if stats is None else _paths_of(stats)
    files = None if stats is None else stats.files_changed
    return Change(
        installation_id=target.installation_id, repository_id=target.repository_id, repo=target.repo,
        sha=commit.sha, branch=branch, kind="commit", state="pending", source="live", pr_number=None,
        pending_pr=diary.open_pull_into(pulls, diary=branches.diary, default=branches.default),
        title=title, author_login=login, author_name=commit.author_name,
        author_is_bot=diary.is_bot(login, commit.author_name), merged_by_login=None,
        occurred_at=_occurred_at(target, commit), utc_offset=diary.utc_offset_minutes(commit.timestamp),
        files_changed=files, additions=None if stats is None else stats.additions,
        deletions=None if stats is None else stats.deletions, paths=paths,
        change_kind=_commit_kind(title, login, commit.author_name, stats), review_id=None)


def _on_a_tracked_branch(repo: str, sha: str, known: set[str], branches: Branches, token: str, gh: Any) -> bool:
    """THE ONE QUESTION A TAG ASKS of its commit, for the push that carries the tag and the backfill that lists it: is
    it known to the diary already, else in the default branch's history, else in the diary branch's."""
    if sha in known:
        return True
    if gh.commit_on_branch(token, repo, branches.default, sha):
        return True
    return branches.diary != branches.default and gh.commit_on_branch(token, repo, branches.diary, sha)


def _record_tag(conn, target: PushTarget, tag: str, branches: Branches, token: str, gh: Any) -> dict:
    """A tag is a release marker when its commit is on a tracked branch: known to the diary already, else in the
    default branch's history, else in the diary branch's."""
    sha = target.head_sha
    if sha is None:
        return {"tag": tag, "released": 0, "why": "tag names no commit"}
    known = diary_store.known_shas(conn, target.repository_id, [sha])
    if not _on_a_tracked_branch(target.repo, sha, known, branches, token, gh):
        return {"tag": tag, "released": 0, "why": "tag on neither tracked branch"}
    released_at = _aware(target.head_timestamp) or target.pushed_at
    if released_at is None:
        return {"tag": tag, "released": 0, "why": "tag names no time"}
    diary_store.write_release(conn, installation_id=target.installation_id, repository_id=target.repository_id,
                              sha=sha, released_at=released_at, tag=tag)
    return {"tag": tag, "released": 1, "why": None}


def record_push(conn, target: PushTarget, *, token: str, gh: Any = github) -> dict:
    """Record a push: a tag as a release marker, a tracked branch's commits as `pending` changes, and queue the settle
    that makes them final. Answers the counts the journal line names."""
    tag = target.tag
    if tag is not None and target.deleted:
        # A deleted tag has no head to read; it only has to be forgotten.
        return {"tag": tag, "forgotten": diary_store.forget_tag(conn, target.repository_id, tag)}
    default = _default_of(conn, target.repository_id, target.default_branch, f"push {target.repo}")
    branches = ensure_branches(conn, installation_id=target.installation_id, repository_id=target.repository_id,
                               repo=target.repo, default_branch=default, token=token, gh=gh)
    if tag is not None:
        return _record_tag(conn, target, tag, branches, token, gh)
    branch = target.branch
    if branch is None:
        return {"ref": target.ref, "untracked": True}
    if not diary.tracked(branch, diary=branches.diary, default=branches.default):
        return {"branch": branch, "untracked": True}
    head = target.head_sha
    if head is None:
        raise WorkerError(f"push {target.repo}@{branch} names no head commit")

    listed = list(target.commits)
    links = gh.commit_pulls(token, target.repo, [c.sha for c in listed] + [head])
    parents = links[head].parents if head in links else None
    if parents is not None and parents >= 2:
        # A merge (an absorb, a local merge): its pull request or its own sha stands for what it brought.
        candidates = [c for c in listed if c.sha == head] or [PushedCommit(
            sha=head, message=None, timestamp=target.head_timestamp, author_name=None, author_login=None)]
    else:
        candidates = listed
    # On the default branch a release marker owns its sha whenever it landed; anywhere else only when the commit
    # reached the branch at or after the release merged (`known_shas`). A push that names no time (practically never:
    # a real one carries `pushed_at`) cannot be told apart from one after the release, so for it the known check counts
    # a marker, while `_occurred_at` falls back to the commit's own timestamp, and THAT is what the release delete
    # compares against the release's merge time.
    reached_at = None if branch == branches.default else target.pushed_at
    known = diary_store.known_shas(conn, target.repository_id, [c.sha for c in candidates], reached_at=reached_at)
    recorded = 0
    owned = 0
    unowned: list[PushedCommit] = []
    for commit in candidates:
        if commit.sha in known:
            recorded += 1
        elif diary.belongs_to_a_merged_pull(
                links[commit.sha].pulls, diary=branches.diary, default=branches.default, branch=branch):
            owned += 1
        else:
            unowned.append(commit)
    # Every read before any write: see the module docstring.
    stats = {c.sha: gh.commit_stats(token, target.repo, c.sha) for c in unowned[:diary.BACKFILL_CHUNK]}
    rows = [_pending_commit(target, branch, c, links[c.sha].pulls, stats.get(c.sha), branches) for c in unowned]
    written = sum(1 for row in rows if diary_store.write_change(conn, row))
    settle_queued: Optional[bool] = None
    if written:
        settle_queued = records.queue_diary_job(
            conn, diary_settle_id(target.installation_id, target.repository_id, target.after),
            event="diary_settle", action=None, kind=KIND_DIARY_SETTLE, state=STATE_PENDING,
            body=settle_body(installation_id=target.installation_id, repository_id=target.repository_id,
                             repo=target.repo, default_branch=branches.default, after=target.after, n=0),
            installation_id=target.installation_id, wait_s=diary.PENDING_FOLD_S)
    return {"branch": branch, "commits": len(candidates), "recorded": recorded, "owned": owned, "pending": written,
            "refused": len(rows) - written, "settle_queued": settle_queued,
            "cut": len(listed) >= PUSH_COMMITS_LISTED}


def _push_line(target: PushTarget, counts: dict) -> str:
    where = f"{target.repo}@{counts.get('branch') or target.tag or target.ref}"
    if "forgotten" in counts:
        return f"diary push {where}: tag deleted, {counts['forgotten']} release rows cleared"
    if counts.get("untracked"):
        return f"diary push {where}: not a tracked branch, nothing recorded"
    if "tag" in counts:
        outcome = "release written" if counts["released"] else f"{counts['why']}, nothing written"
        return f"diary push {where}: {outcome}"
    line = (f"diary push {where}: {counts['commits']} commits, {counts['recorded']} already recorded, "
            f"{counts['owned']} of merged pull requests, {counts['pending']} pending")
    if counts["refused"]:
        line += f", {counts['refused']} refused by the dedup"
    if counts["settle_queued"] is False:
        line += ", settle already queued"
    if counts["cut"]:
        line += (f", payload cut at {PUSH_COMMITS_LISTED} commits, "
                 "older commits of this push not recorded")
    return line


def _push_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any) -> None:
    target = push_from_body(delivery.body)
    if target is None:
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary push and names no push")
    token = _admit(conn, target.installation_id, target.repository_id, token_for, f"push {target.repo}")
    if token is None:
        return
    _say(_push_line(target, record_push(conn, target, token=token, gh=gh)))


# --- the settle -------------------------------------------------------------------------


def settle_body(*, installation_id: int, repository_id: int, repo: str, default_branch: str, after: str,
                n: int = 0) -> bytes:
    """THE ONE SHAPE of a settle job's body, which `_settle_of` reads back."""
    return json.dumps({"installation": {"id": installation_id},
                       "repository": {"id": repository_id, "full_name": repo, "default_branch": default_branch},
                       "after": after, "n": n}, separators=(",", ":")).encode()


def settle(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, after: str, n: int,
           token: str, gh: Any = github) -> dict:
    """Look again at the pending commits that are old enough: drop those a merged pull request owns by now (a rebased
    release's commits, linked late), fill the stats of the rest that were never read, and make them final. When more
    are due than one pass takes, queue the next round with no wait."""
    branches = _ensure_stored_first(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                                    named=default_branch, token=token, gh=gh)
    due = diary_store.pending_due(conn, repository_id, limit=diary.BACKFILL_CHUNK)
    links = gh.commit_pulls(token, repo, [sha for sha, _, _ in due]) if due else {}
    dropped: list[str] = []
    kept: list[tuple[str, bool]] = []
    for sha, has_paths, branch in due:
        # The row's own branch: a rebased release's commit is owned on the default branch and a change on the diary one.
        if diary.belongs_to_a_merged_pull(links[sha].pulls, diary=branches.diary, default=branches.default,
                                          branch=branch):
            dropped.append(sha)
        else:
            kept.append((sha, has_paths))
    stats = {sha: gh.commit_stats(token, repo, sha) for sha, has_paths in kept if not has_paths}
    diary_store.drop_pending(conn, repository_id, dropped)
    subjects = diary_store.pending_subjects(conn, repository_id, list(stats))
    for sha, read in stats.items():
        title, login, name = subjects.get(sha, (None, None, None))
        diary_store.fill_stats(conn, repository_id, sha, additions=read.additions, deletions=read.deletions,
                               files_changed=read.files_changed, paths=_paths_of(read),
                               change_kind=_commit_kind(title, login, name, read))
    finalized = diary_store.finalize_pending(conn, repository_id, [sha for sha, _ in kept])
    # EVERY KEPT SHA, and not only the `finalized` count's worth: `finalize_pending` answers a number, and a sha a pull request took
    # in between is a `pr` row now, for which `summary_target(..., "commit")` answers nothing, so the queue is the gate.
    for sha, _ in kept:
        _queue_summary(conn, installation_id=installation_id, repository_id=repository_id, repo=repo, sha=sha,
                       row_kind="commit")
    more = bool(diary_store.pending_due(conn, repository_id, limit=1))
    if more:
        records.queue_diary_job(
            conn, diary_settle_id(installation_id, repository_id, after, n + 1), event="diary_settle", action=None,
            kind=KIND_DIARY_SETTLE, state=STATE_PENDING,
            body=settle_body(installation_id=installation_id, repository_id=repository_id, repo=repo,
                             default_branch=branches.default, after=after, n=n + 1),
            installation_id=installation_id)
    return {"due": len(due), "dropped": len(dropped), "final": finalized, "filled": len(stats), "more": more}


def _settle_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any) -> None:
    try:
        body = json.loads(delivery.body)
        installation_id = body["installation"]["id"]
        repository_id = body["repository"]["id"]
        repo = body["repository"]["full_name"]
        default_branch = body["repository"]["default_branch"]
        after = body["after"]
        n = body["n"]
    except (ValueError, KeyError, TypeError):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary settle and its body is not one") from None
    token = _admit(conn, installation_id, repository_id, token_for, f"settle {repo}")
    if token is None:
        return
    counts = settle(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                    default_branch=default_branch, after=after, n=n, token=token, gh=gh)
    _say(f"diary settle {repo}: {counts['due']} due, {counts['dropped']} of merged pull requests, "
         f"{counts['final']} final" + (", more due, next round queued" if counts["more"] else ""))


# --- the backfill -----------------------------------------------------------------------


def backfill_body(*, installation_id: int, repository_id: int, repo: str, default_branch: str) -> bytes:
    """THE ONE SHAPE of a backfill chunk's body, which `_chunk_ids` reads back."""
    return json.dumps({"installation": {"id": installation_id},
                       "repository": {"id": repository_id, "full_name": repo, "default_branch": default_branch}},
                      separators=(",", ":")).encode()


def _queue_chunk(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, chunk: int) -> bool:
    """Queue chunk number `chunk` of a repository's backfill. Answers whether a row was written."""
    return records.queue_diary_job(
        conn, diary_backfill_id(installation_id, repository_id, chunk), event="diary_backfill", action=None,
        kind=KIND_DIARY_BACKFILL, state=STATE_PENDING,
        body=backfill_body(installation_id=installation_id, repository_id=repository_id, repo=repo,
                           default_branch=default_branch),
        installation_id=installation_id)


def start(conn, *, installation_id: int, repository_ids: Optional[Sequence[int]], token: str, gh: Any = github,
          capped: bool = True) -> int:
    """Open the backfill of the installation's repositories and queue each one's first chunk. Answers how many it
    opened.

    `repository_ids` names exactly the repositories to open (every one the installation reaches among them); `None`
    means all of them, newest push first and a repository with no push time last, and then only the first
    `diary.BACKFILL_AT_INSTALL` that have no backfill yet are opened, unless the caller says `capped=False`. A
    repository that already has a backfill under this installation is left alone and does not spend the cap.
    """
    installed = list(gh.installed_repositories(token))
    reached = {repository.id for repository in installed}
    named = None if repository_ids is None else set(repository_ids)
    if named is not None:
        installed = [repository for repository in installed if repository.id in named]
    dated = sorted((r for r in installed if r.pushed_at is not None), key=lambda r: r.pushed_at, reverse=True)
    ordered = dated + [r for r in installed if r.pushed_at is None]
    limit = diary.BACKFILL_AT_INSTALL if named is None and capped else None
    since = _window_start()
    opened = 0
    already = 0
    unqueued = 0
    left_out = 0
    for index, repository in enumerate(ordered):
        if limit is not None and opened >= limit:
            left_out = len(ordered) - index
            break
        if not diary_store.open_backfill(conn, installation_id=installation_id, repository_id=repository.id,
                                         repo=repository.full_name, since=since):
            already += 1
            continue
        opened += 1
        if not _queue_chunk(conn, installation_id=installation_id, repository_id=repository.id,
                            repo=repository.full_name, default_branch=repository.default_branch, chunk=0):
            unqueued += 1
    line = f"diary start installation {installation_id}: {opened} backfills opened"
    if left_out:
        line += f", {left_out} left out by the cap"
    if already:
        line += f", {already} already had one"
    if named is not None and named - reached:
        line += f", {len(named - reached)} named but not reached by the installation"
    if unqueued:
        line += f", {unqueued} first chunks were already queued"
    _say(line)
    return opened


def request_backfill(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str) -> bool:
    """The lazy start of a repository the install-time cap left out, asked for on its first visit: an `allowed`
    installation only, and one backfill per repository. Answers whether a backfill was opened."""
    why = _refusal(conn, installation_id, pending_ok=False)
    if why is not None:
        _say(f"diary backfill {repo}: requested, but installation {installation_id} is {why}, nothing opened")
        return False
    if not diary_store.open_backfill(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                                     since=_window_start()):
        return False
    queued = _queue_chunk(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                          default_branch=default_branch, chunk=0)
    _say(f"diary backfill {repo}: requested, opened" + ("" if queued else ", but its first chunk was already queued"))
    return True


def _last_chunk_default(conn, installation_id: int, repository_id: int, chunks: int) -> Optional[str]:
    """The default branch the backfill's last queued chunk was written with, when the repository has no stored pair
    (the chunk that stopped it ran before any read). `None` when that body is gone or says nothing."""
    row = conn.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = %s",
                       (diary_backfill_id(installation_id, repository_id, chunks),)).fetchone()
    if row is None:
        return None
    try:
        named = json.loads(bytes(row[0]))["repository"]["default_branch"]
    except (ValueError, KeyError, TypeError):
        return None
    return named if isinstance(named, str) and named else None


def resume_stopped_backfills(conn) -> int:
    """Run every `stopped` backfill again whose installation the diary works for now (the same `_refusal` gate a chunk
    uses). Answers how many were queued again.

    A block stops a backfill (its waiting chunk runs, meets the status gate and stops it) and an `allowed` move
    afterwards cannot start it again: the start that move queues (`records.queue_diary_start_on_admission`) skips a
    repository that has a row. This is the hourly reconcile's half of that, by the path a diary-branch
    flip takes (`_rewind_and_queue`). A `failed` backfill is left alone. The default branch is the stored one, else the
    one in the last chunk's body; a backfill with neither is named in the journal and stays stopped."""
    gate: dict[int, Optional[str]] = {}
    resumed = 0
    for installation_id, repository_id, repo, chunks in diary_store.stopped_backfills(conn):
        if installation_id not in gate:
            gate[installation_id] = _refusal(conn, installation_id, pending_ok=False)
        if gate[installation_id] is not None:
            continue
        stored = diary_store.stored_branches(conn, repository_id)
        default = stored.default if stored is not None else _last_chunk_default(
            conn, installation_id, repository_id, chunks)
        if default is None:
            _say(f"diary backfill {repo}: stopped, and no default branch is known to resume it with")
            continue
        chunk, queued = _rewind_and_queue(conn, installation_id=installation_id, repository_id=repository_id,
                                          repo=repo, default_branch=default)
        if chunk is None:
            continue
        resumed += 1
        _say(f"diary backfill {repo}: resumed after a stop, " + (
            f"chunk {chunk} queued" if queued else f"chunk {chunk} was already queued"))
    return resumed


def _queue_unsummarised(conn, installation_id: int) -> Optional[int]:
    """`diary_summary_job.queue_unsummarised`, imported late for the reason `_queue_summary` gives, in a savepoint for the reason it
    gives: a failure is a journal line and `None`, and the job or the tick that asked goes on. Its backstop is the hourly catch-up,
    which holds only for an `allowed` installation."""
    from diffox.service import diary_summary_job as summary  # noqa: PLC0415
    try:
        with conn.transaction():
            return summary.queue_unsummarised(conn, installation_id)
    except Exception as exc:  # noqa: BLE001 - see above
        _queue_failed(exc, f"installation:{installation_id}", "catch-up")
        return None


def queue_summary_catch_up(conn) -> Optional[int]:
    """THE HOURLY CATCH-UP of the summaries: one installation per tick, the lowest `allowed` one with a change still waiting
    (`diary_store.installation_awaiting_summaries`), through `queue_unsummarised`. Answers how many jobs it queued, 0 when no
    installation waits, and `None` when it FAILED, so a dead pass and an empty one are not the same record. It covers history
    recorded before the summaries existed and whatever a hook missed. A tick queues at most `diary.SUMMARY_CATCH_UP_PER_PASS` jobs,
    and the money they can set going is bounded by the ceilings, which the jobs enforce when they run.

    ITS OWN SAVEPOINT, because it shares the tick's transaction with the sweeps before it and the price journal after it: a
    failure rolls back only this pass, is named in the journal by its exception's class, and the tick goes on. A failed pass
    leaves no job behind and the next hour asks again.

    AN ACCOUNT WITH NO ANTHROPIC KEY OF ITS OWN is never the one named (step 6 of the own-key program;
    `diary_store.installation_awaiting_summaries` says why), and the hour after it stores one, its waiting changes are queued
    here."""
    try:
        with conn.transaction():
            installation_id = diary_store.installation_awaiting_summaries(conn)
            if installation_id is None:
                return 0
            queued = _queue_unsummarised(conn, installation_id)
            if queued is None:
                return None  # said on stderr by the wrapper
    except Exception as exc:  # noqa: BLE001 - the tick's other errands do not depend on this one
        _say(f"diary summary catch-up: FAILED ({type(exc).__name__}), nothing queued this hour")
        return None
    _say(f"diary summary catch-up installation {installation_id}: {queued} summaries queued")
    return queued


def _start_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any) -> None:
    try:
        body = json.loads(delivery.body)
        installation_id = body["installation"]["id"]
        repositories = body["repositories"]
        everything = body["all"]
    except (ValueError, KeyError, TypeError):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary start and its body is not one") from None
    if repositories is not None and not isinstance(repositories, list):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary start and its repositories are not a list")
    if not isinstance(everything, bool):
        raise WorkerError(f"delivery {delivery.delivery_id} was queued as a diary start and its `all` is not a yes or no")
    # Pending starts nothing (spec §5.4): the operator's approval queues a start of its own.
    why = _refusal(conn, installation_id, pending_ok=False)
    if why is not None:
        _say(f"diary start installation {installation_id}: installation is {why}, no backfill started")
        return
    # THE BODY SAYS WHICH START IS UNCAPPED (`records.queue_diary_start`): `"all": true` is the front door's answer to
    # an `added` it could not read, and every other start over the installation's repositories is capped — the
    # account's own and a keyed move back into `allowed` alike. A start that names its repositories is never capped.
    start(conn, installation_id=installation_id, repository_ids=repositories, token=token_for(installation_id), gh=gh,
          capped=not everything)
    # THE CATCH-UP FOR WHAT THE ACCOUNT RECORDED WHILE `pending`: a live change of a pending installation is recorded and not
    # queued (the decision is `pending`, which writes nothing), and admission is the one moment that changes it. After the
    # start's reads, so it is database work only.
    queued = _queue_unsummarised(conn, installation_id)
    if queued is not None:  # a failure is said on stderr by the wrapper, and the backfill it follows is already started
        _say(f"diary start installation {installation_id}: {queued} summaries queued for what was already recorded")


def _chunk_ids(delivery: Delivery) -> tuple[int, int, str, str]:
    try:
        body = json.loads(delivery.body)
        return (body["installation"]["id"], body["repository"]["id"], body["repository"]["full_name"],
                body["repository"]["default_branch"])
    except (ValueError, KeyError, TypeError):
        raise WorkerError(
            f"delivery {delivery.delivery_id} was queued as a diary backfill and its body is not one") from None


def _idle(state: Optional[str]) -> dict:
    """What a chunk answers when its backfill has nothing to run: no row, or a finished one."""
    return {"idle": "no backfill" if state is None else state}


def _cut_of(row: diary_store.Backfill) -> bool:
    """Whether the run so far left history unread at the ceiling, which its cursor carries. A run that ends early
    (stopped, failed) keeps that fact in the row's `cut` column; a cursor that cannot be read says nothing."""
    try:
        return Cursor.loads(row.cursor).cut
    except ValueError:
        return False


def _stop_backfill(conn, installation_id: int, repository_id: int, why: str, *, error: Optional[str] = None) -> dict:
    """End a live backfill as `stopped`, so its row says why: `why` is the journal's words and `error` the row's (`None`
    for a block or an uninstall, which the hourly resume runs again). A row that is already finished is left exactly
    as it is."""
    row = diary_store.backfill_of(conn, installation_id, repository_id)
    if row is None or row.state not in _LIVE_BACKFILL:
        return _idle(None if row is None else row.state)
    diary_store.finish_backfill(conn, installation_id, repository_id, state="stopped", recorded=row.recorded,
                                cut=_cut_of(row), error=error)
    return {"stopped": why}


@dataclass(frozen=True)
class _Read:
    """What one page of a phase gave: the changes it wrote, the release markers, the entries passed over, where the
    chain goes next (`None` after the last phase) and whether the room left under the ceiling stopped it short of
    examining everything on the page."""

    changes: int
    releases: int
    passed: int
    following: Optional[Cursor]
    unread: bool = False
    budget_unread: Optional[str] = None


def _next_phase(phase: str, branches: Branches, cut: bool) -> Optional[Cursor]:
    """The phase after `phase`, or `None` after the last. The default branch's commits are skipped when the diary
    branch is the default branch: that history was just read."""
    for later in PHASES[PHASES.index(phase) + 1:]:
        if later == "commits:default" and branches.default == branches.diary:
            continue
        return Cursor(later, None, cut)
    return None


def _backfill_pulls(conn, row: diary_store.Backfill, cursor: Cursor, branches: Branches, room: int, token: str,
                    gh: Any) -> _Read:
    """One page of merged pull requests. Their reads are interleaved with their writes here (see the module docstring)."""
    page = gh.merged_pull_requests(token, row.repo, since=row.since, after=cursor.after, first=diary.BACKFILL_CHUNK)
    changes = 0
    releases = 0
    passed = 0
    unread = False
    for pull in page.items:
        if changes >= room:
            unread = True
            break
        role = record_merged_pull(conn, installation_id=row.installation_id, repository_id=row.repository_id,
                                  repo=row.repo, pull=pull, branches=branches, token=token, source="backfill", gh=gh)
        if role == "change":
            changes += 1
        elif role == "release":
            releases += 1
        else:
            passed += 1
    following = (Cursor("prs", page.next_cursor, cursor.cut) if page.next_cursor
                 else _next_phase("prs", branches, cursor.cut))
    return _Read(changes, releases, passed, following, unread)


def _backfill_commits(conn, row: diary_store.Backfill, cursor: Cursor, branches: Branches, room: int, token: str,
                      gh: Any) -> _Read:
    """One page of a branch's history.

    A commit is passed over when the diary already holds its sha (a pull request's merge commit or a release's) or a
    merged pull request owns it. THE KNOWN CHECK ASKS NO TIME (`reached_at=None`): a backfill cannot know when a commit
    reached a branch, so a release marker hides its sha, and the pull-request phase has already run by now."""
    branch = branches.diary if cursor.phase == "commits:diary" else branches.default
    page = gh.branch_commits(token, row.repo, branch, since=row.since, after=cursor.after, first=diary.BACKFILL_CHUNK)
    known = diary_store.known_shas(conn, row.repository_id, [c.sha for c in page.items])
    wanted = [c for c in page.items if c.sha not in known and not diary.belongs_to_a_merged_pull(
        c.pulls, diary=branches.diary, default=branches.default, branch=branch)]
    kept = wanted[:room]
    # THE RESERVE AGAIN, before the reads that cost it: one REST read per commit kept, up to a page of them.
    unread_budget = _keep_budget(token, gh) if kept else None
    # Every read before any write: a retry that found these commits written would skip them as known.
    stats = {c.sha: gh.commit_stats(token, row.repo, c.sha) for c in kept}
    written = 0
    for commit in kept:
        read = stats[commit.sha]
        if diary_store.write_change(conn, Change(
            installation_id=row.installation_id, repository_id=row.repository_id, repo=row.repo, sha=commit.sha,
            branch=branch, kind="commit", state="final", source="backfill", pr_number=None, pending_pr=None,
            title=commit.subject, author_login=commit.author_login, author_name=commit.author_name,
            author_is_bot=diary.is_bot(commit.author_login, commit.author_name), merged_by_login=None,
            occurred_at=commit.committed_at, utc_offset=commit.utc_offset, files_changed=read.files_changed,
            additions=read.additions, deletions=read.deletions, paths=_paths_of(read),
            change_kind=_commit_kind(commit.subject, commit.author_login, commit.author_name, read),
            review_id=None)):
            written += 1
        _queue_summary(conn, installation_id=row.installation_id, repository_id=row.repository_id, repo=row.repo,
                       sha=commit.sha, row_kind="commit")
    following = (Cursor(cursor.phase, page.next_cursor, cursor.cut) if page.next_cursor
                 else _next_phase(cursor.phase, branches, cursor.cut))
    return _Read(written, 0, len(page.items) - written, following, len(wanted) > len(kept), unread_budget)


def _backfill_tags(conn, row: diary_store.Backfill, cursor: Cursor, branches: Branches, token: str,
                   gh: Any) -> _Read:
    """One page of tags. The tags are the last phase, so a release pull request's merge commit is a known sha by now
    and needs no compare."""
    page = gh.repository_tags(token, row.repo, after=cursor.after)
    dated = [t for t in page.items if t.tagged_at is not None]
    inside = [t for t in dated if t.tagged_at >= row.since]
    known = diary_store.known_shas(conn, row.repository_id, [t.sha for t in inside])
    releases = [t for t in inside if _on_a_tracked_branch(row.repo, t.sha, known, branches, token, gh)]
    for tag in releases:
        diary_store.write_release(conn, installation_id=row.installation_id, repository_id=row.repository_id,
                                  sha=tag.sha, released_at=tag.tagged_at, tag=tag.name)
    # Tags come newest commit first, so a page that ends before the window leaves nothing further inside it. A page
    # with no dated tag proves nothing, and the listing is read on.
    inside_window = not dated or dated[-1].tagged_at >= row.since
    following = Cursor("tags", page.next_cursor, cursor.cut) if page.next_cursor and inside_window else None
    return _Read(0, len(releases), len(page.items) - len(releases), following)


def backfill_chunk(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, token: str,
                   gh: Any = github) -> dict:
    """Run one chunk of a repository's backfill: one page of the phase its cursor names, at most
    `diary.BACKFILL_CHUNK` long, written, with the next chunk queued. Answers the counts the journal line names.

    THE ORDER IS THE LOCK ORDER (module docstring): the installation's status, then whether the backfill has anything
    left to run (both without a lock, so a blocked installation or a finished backfill costs no GitHub call), then the
    branches (which may rewind the row), and only then the row itself, `FOR UPDATE`, read once, with the branches read
    again beside it (a flip that committed while we waited has stored a new pair). A late chunk of an
    installation that is blocked or gone stops the backfill, and one of a finished backfill changes nothing.

    THE CEILING. `diary.BACKFILL_CEILING` changes stop the COUNTING phases, not the tags: markers do not count toward
    it, so the window's tag releases are still written. The run is `cut` only when the ceiling left something unread
    in a counting phase, and a run that lands on it with nothing left is not.

    A REPOSITORY GITHUB NO LONGER SHOWS (a `GitHubError` with status 404, from any read of the chunk) stops the backfill
    with `REPOSITORY_UNREACHABLE` as its error, and the job ends without raising: it would answer 404 on every attempt
    and end `failed`, which spec §9 reads as GitHub breaking. What the chunk wrote before the 404 stays (each row is
    written as a retry would write it), and `recorded` stays what it was before the chunk."""
    why = _refusal(conn, installation_id, pending_ok=False)
    if why is not None:
        return _stop_backfill(conn, installation_id, repository_id, f"installation is {why}")
    state = diary_store.backfill_state(conn, installation_id, repository_id)
    if state not in _LIVE_BACKFILL:
        return _idle(state)
    try:
        return _read_chunk(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                           default_branch=default_branch, token=token, gh=gh)
    except github.GitHubError as exc:
        if isinstance(exc, github.RateLimited) or exc.status != 404:
            raise
        return _stop_backfill(conn, installation_id, repository_id, f"{REPOSITORY_UNREACHABLE} (GitHub answered 404)",
                              error=REPOSITORY_UNREACHABLE)


def _keep_budget(token: str, gh: Any) -> Optional[str]:
    """THE RESERVE: raise `queue.Later` until the budget's reset when the installation's REST core budget is under
    `diary.DIARY_BUDGET_RESERVE` of its limit, so a backfill leaves reviews their share of the token they use too.
    No row of the chunk is written before it (a re-derived branch pair may be, which a retry finds done: the module
    docstring's exception). Answers `None` when the budget was read and is enough, and the class name of the
    failure when it could not be read: the reserve is a courtesy (GitHub's own limit still refuses), so an unreadable
    budget never holds the diary back, and the chunk's journal line says it was not read. A rate limit on the read
    itself is not "unreadable": it propagates, and becomes `Later` with GitHub's own wait."""
    try:
        budget = gh.core_budget(token)
    except github.RateLimited:
        raise
    except (github.GitHubError, OSError) as exc:
        return type(exc).__name__
    if budget.remaining < budget.limit * diary.DIARY_BUDGET_RESERVE:
        raise queue.Later(max(0, budget.reset - int(time.time())),
                          f"GitHub budget kept for reviews: {budget.remaining}/{budget.limit}")
    return None


def _read_chunk(conn, *, installation_id: int, repository_id: int, repo: str, default_branch: str, token: str,
                gh: Any) -> dict:
    """`backfill_chunk`'s reads and writes, after its gates: the budget, the branches, the row under its lock, one
    page."""
    unread_budget = _keep_budget(token, gh)
    branches = _ensure_stored_first(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                                    named=default_branch, token=token, gh=gh)
    row = diary_store.backfill_of(conn, installation_id, repository_id)
    if row is None or row.state not in _LIVE_BACKFILL:
        return _idle(None if row is None else row.state)
    # RE-READ UNDER THE LOCK: a live job's flip may have stored a new pair and rewound this row while we waited for it,
    # and the pair read above is the one from before. The row and the branches are two halves of one operation and
    # must be read together; the statement sees the committed flip, and the pair exists by now.
    branches = diary_store.stored_branches(conn, repository_id)
    cursor = Cursor.loads(row.cursor)
    room = diary.BACKFILL_CEILING - row.recorded
    if cursor.phase == "prs":
        read = _backfill_pulls(conn, row, cursor, branches, room, token, gh)
    elif cursor.phase == "tags":
        read = _backfill_tags(conn, row, cursor, branches, token, gh)
    else:
        read = _backfill_commits(conn, row, cursor, branches, room, token, gh)
    total = row.recorded + read.changes  # a release is a marker: only a change counts toward the ceiling
    following = read.following
    at_ceiling = cursor.phase != "tags" and total >= diary.BACKFILL_CEILING
    if at_ceiling:
        left = read.unread or (following is not None and following.phase != "tags")
        following = Cursor("tags", None, cursor.cut or left)
    out: dict[str, Any] = {"phase": cursor.phase, "recorded": read.changes, "releases": read.releases,
                           "passed": read.passed, "total": total, "ceiling": at_ceiling, "cut": False,
                           "chunk": None, "queued": None, "state": "running",
                           "budget_unread": unread_budget or read.budget_unread}
    if following is None:
        diary_store.finish_backfill(conn, installation_id, repository_id, state="done", recorded=total,
                                    cut=cursor.cut)
        out.update(state="done", cut=cursor.cut)
    else:
        chunk = diary_store.advance_backfill(conn, installation_id, repository_id, cursor=following.dumps(),
                                             recorded=total)
        out.update(chunk=chunk, cut=following.cut,
                   queued=_queue_chunk(conn, installation_id=installation_id, repository_id=repository_id,
                                       repo=repo, default_branch=branches.default, chunk=chunk))
    return out


def _chunk_line(repo: str, out: dict) -> str:
    if "stopped" in out:
        return f"diary backfill {repo}: stopped, {out['stopped']}"
    if "idle" in out:
        return f"diary backfill {repo}: chunk found the backfill {out['idle']}, nothing to do"
    line = (f"diary backfill {repo}: {out['phase']}, {out['recorded']} recorded, {out['releases']} releases, "
            f"{out['passed']} passed over, {out['total']} so far")
    if out["budget_unread"]:
        line += f", GitHub budget unreadable ({out['budget_unread']}), read on"
    if out["ceiling"]:
        line += f", ceiling of {diary.BACKFILL_CEILING} reached, " + (
            "older changes not recorded" if out["cut"] else "nothing left unread")
    if out["state"] == "done":
        return line + ", backfill done"
    return line + (f", chunk {out['chunk']} queued" if out["queued"] else f", chunk {out['chunk']} was already queued")


def _backfill_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any) -> None:
    installation_id, repository_id, repo, default_branch = _chunk_ids(delivery)
    # The status is read first and the token minted after it, so a blocked or gone installation costs no GitHub call.
    why = _refusal(conn, installation_id, pending_ok=False)
    if why is not None:
        out = _stop_backfill(conn, installation_id, repository_id, f"installation is {why}")
    else:
        out = backfill_chunk(conn, installation_id=installation_id, repository_id=repository_id, repo=repo,
                             default_branch=default_branch, token=token_for(installation_id), gh=gh)
    _say(_chunk_line(repo, out))


def _mark_backfill_failed(conn, delivery: Delivery, exc: BaseException) -> None:
    """The last attempt of a chunk failed: say so in the backfill row (spec §9's failure rate reads it). The class name
    is written and never the message (`worker._describe`'s rule). The write runs in a savepoint and only on a healthy
    transaction: on an aborted one it would raise over the original failure, and the worker rolls back to its own
    savepoint anyway, which would drop it. The savepoint lives inside the claim's transaction, so releasing it commits
    nothing. A database error in the marking itself is journalled and swallowed here: the caller re-raises the ORIGINAL
    failure, which is the one the worker must record."""
    try:
        installation_id, repository_id, repo, _ = _chunk_ids(delivery)
    except WorkerError:
        _say(f"diary backfill {delivery.delivery_id}: failed its last attempt and its body names no repository, "
             "so it could not be marked failed")
        return
    if conn.info.transaction_status == TransactionStatus.INERROR:
        _say(f"diary backfill {repo}: failed its last attempt ({type(exc).__name__}) and could not be marked failed, "
             "the transaction is aborted")
        return
    try:
        with conn.transaction():
            row = diary_store.backfill_of(conn, installation_id, repository_id)
            if row is None or row.state not in _LIVE_BACKFILL:
                return
            diary_store.finish_backfill(conn, installation_id, repository_id, state="failed",
                                        recorded=row.recorded, cut=_cut_of(row), error=type(exc).__name__)
    except Exception as marking:  # noqa: BLE001 - the original failure must not be replaced by this one
        _say(f"diary backfill {repo}: the failed marking could not be written: {type(marking).__name__}")
        return
    _say(f"diary backfill {repo}: failed its last attempt ({type(exc).__name__}), marked failed")


# --- a summary --------------------------------------------------------------------------


def _summary_job(conn, delivery: Delivery, token_for: Callable[[int], str], gh: Any,
                 summariser: "Optional[Summariser]") -> None:
    """One change's summary: the body names the change, `diary_summary_job.summarise_change` does the reading, the call and the
    storing, and the journal line says what became of it. `_refusal` is not asked: `decide`, inside, is the one status gate of
    this job, and the token is minted only after it says yes."""
    from diffox.service import diary_summary_job as summary  # noqa: PLC0415 - it imports this module

    if summariser is None:
        raise WorkerError(f"delivery {delivery.delivery_id} is a diary summary and this worker was handed no summariser")
    _installation_id, repository_id, repo, sha, row_kind = summary.summary_ids(delivery)
    target = diary_store.summary_target(conn, repository_id, sha, row_kind)
    if target is None:
        _say(f"diary summary {repo}@{sha[:7]}: no {row_kind} row for it, nothing to do")
        return
    lang = summary.language_of(conn, target.installation_id, summariser.default_lang)
    out = summary.summarise_change(conn, target=target, token_for=lambda: token_for(target.installation_id), gh=gh,
                                   summariser=summariser, lang=lang)
    _say(summary.summary_line(repo, summary.label_of(sha, target.pr_number), out))


def _mark_summary_failed(conn, delivery: Delivery, exc: BaseException) -> None:
    """The last attempt of a summary job failed: write the one `error` row (attempt -1), by the exception's class name and never its
    message, with `_mark_backfill_failed`'s three guards. A transaction already in error gets no write (it would raise over the
    original failure, which the caller re-raises); the write runs in a savepoint, so a database error in the marking is journalled
    and swallowed; and a change whose row is gone has nothing to attach the row to, which is said and not written. `error` does
    not settle a change (`diary_summary.settled`), so a requeue tries again."""
    from diffox.service import diary_summary_job as summary  # noqa: PLC0415

    try:
        _installation_id, repository_id, repo, sha, row_kind = summary.summary_ids(delivery)
    except WorkerError:
        _say(f"diary summary {delivery.delivery_id}: failed its last attempt and its body names no change, "
             "so it could not be marked failed")
        return
    name = f"{repo}@{sha[:7]}"
    if conn.info.transaction_status == TransactionStatus.INERROR:
        _say(f"diary summary {name}: failed its last attempt ({type(exc).__name__}) and could not be marked failed, "
             "the transaction is aborted")
        return
    try:
        with conn.transaction():
            target = diary_store.summary_target(conn, repository_id, sha, row_kind)
            if target is None:
                _say(f"diary summary {name}: failed its last attempt ({type(exc).__name__}) and its row is gone, "
                     "so it could not be marked failed")
                return
            diary_store.record_call(conn, target, attempt=-1, outcome="error", reason=type(exc).__name__)
    except Exception as marking:  # noqa: BLE001 - the original failure must not be replaced by this one
        _say(f"diary summary {name}: the failed marking could not be written: {type(marking).__name__}")
        return
    _say(f"diary summary {name}: failed its last attempt ({type(exc).__name__}), marked failed")
