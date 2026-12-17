"""Helpers the repo diary's service tests share: the one fake GitHub, the delivery builders and the row readers.

Tasks 8 and 9 both import this module, so everything here is general: a test sets the fake's attributes, runs a job
and reads rows back. The payloads are not imagined. A push is `diary_push_payload.json`, a real delivery, with only
the fields a case is about changed; a closed pull request is `test_webhook._closed`. THE FAKE CALLS NO NETWORK: it
answers with `github`'s own dataclasses, so a test that built a field the real client does not return would not
construct.
"""
from __future__ import annotations

import copy
import itertools
import json
import pathlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from diffox.llm import client as llm_client
from diffox.llm.call_stage import current_label, current_stage
from diffox.service import diary, diary_store, github, queue
from diffox.service.diary import AssociatedPull
from diffox.service.identity import diary_backfill_id, diary_pr_id, diary_settle_id, diary_start_id
from diffox.service.states import (KIND_DIARY_BACKFILL, KIND_DIARY_PR, KIND_DIARY_PUSH, KIND_DIARY_SETTLE,
                                   KIND_DIARY_START)
from tests.service.test_webhook import _closed

P = AssociatedPull

_PUSH = json.loads((pathlib.Path(__file__).parent / "diary_push_payload.json").read_text())
#: The installation budget the fake answers unless a test sets another: the real `GET /rate_limit` answer beside this
#: file (`test_the_diary_github_reads.py` says where it came from), read by the real reader.
BUDGET = github.core_budget("t", request=lambda method, path, *, token, **kw: (
    200, json.loads((pathlib.Path(__file__).parent / "diary_rest_rate_limit.json").read_text())))
#: The fixture's `head_commit.timestamp`, parsed: what a tag push dates its release by.
_HEAD_TIME = datetime.fromisoformat(_PUSH["head_commit"]["timestamp"])
_MERGED_AT = datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc)
#: A moment before a pull request merged at `_MERGED_AT` and one after it, for a push to carry as `pushed_at`.
_BEFORE_MERGE = _MERGED_AT - timedelta(days=1)
_AFTER_MERGE = _MERGED_AT + timedelta(days=1)
_REPO = "acme/widgets"


def _job(db, delivery_id: str) -> Optional[tuple[str, str, Optional[str]]]:
    """`(kind, state, event)` of one queued row, or `None` when no row has that id.

    THE ONLY DEFINITION OF THAT SHAPE. A caller that wants only the first two compares
    `_job(...)[:2]`; it does not write its own query."""
    row = db.execute("SELECT kind, state, event FROM webhook_deliveries WHERE delivery_id = %s",
                     (delivery_id,)).fetchone()
    return None if row is None else (row[0], row[1], row[2])


# --- the fake GitHub ------------------------------------------------------------------


class _Gh:
    """A namespace with `github`'s function names. Every call is recorded by name, and `raise_on` makes one raise.

    THE `gh` FIXTURE IS IN `conftest.py`, where `db` is. `parents` maps a sha to its parent count and a sha it does not
    name has one; a sha mapped to `None` answers `None`, which is what GitHub gives for a count it did not state.
    """

    def __init__(self) -> None:
        self.pull: Optional[github.MergedPull] = None
        self.assoc: dict[str, tuple[AssociatedPull, ...]] = {}
        self.parents: dict[str, int] = {}
        self.on_branch: dict[str, set[str]] = {}
        self.pulls_page: Optional[tuple[Any, Optional[str]]] = None
        self.pulls_by_base: Optional[dict[str, int]] = None
        self.history: tuple[Any, Optional[str]] = ((), None)
        self.tags: tuple[Any, Optional[str]] = ((), None)
        self.installed: list[Any] = []
        #: One budget, or a list answered in turn (the last one repeats).
        self.budget: Any = BUDGET
        self.stats = github.CommitStats(1, 1, 1, ("src/a.py",))
        self.pr_paths: tuple[str, ...] = ("src/widgets/a.py",)
        #: What the summary job's three reads answer: a pull request's body and files, and a commit's text.
        self.pr_body: str = ""
        self.pr_files: tuple[diary.ChangedFile, ...] = ()
        self.commit: github.CommitText = github.CommitText("", ())
        self.calls: list[str] = []
        self._kwargs: dict[str, dict[str, Any]] = {}
        self._raise: dict[str, Exception] = {}

    # ---- what a test reads back
    def count(self, name: str) -> int:
        return self.calls.count(name)

    def last(self, name: str) -> dict[str, Any]:
        """The keyword arguments of the last call to `name`."""
        return self._kwargs[name]

    def raise_on(self, name: str, exc: Exception) -> None:
        self._raise[name] = exc

    def empty_pages(self) -> None:
        """Every listing is an empty last page."""
        self.pulls_page, self.pulls_by_base = ((), None), None
        self.history, self.tags = ((), None), ((), None)

    def _enter(self, name: str, kwargs: dict[str, Any]) -> None:
        self.calls.append(name)
        self._kwargs[name] = kwargs
        if name in self._raise:
            raise self._raise[name]

    # ---- github's functions
    def merged_pull_request(self, token, repo, number, **kw):
        self._enter("merged_pull_request", dict(kw, number=number))
        return self.pull

    def pull_request_paths(self, token, repo, number, **kw):
        self._enter("pull_request_paths", dict(kw, number=number))
        return self.pr_paths

    def commit_pulls(self, token, repo, shas, **kw):
        self._enter("commit_pulls", dict(kw, shas=list(shas)))
        return {sha: github.CommitLinks(tuple(self.assoc.get(sha, ())), self.parents.get(sha, 1)) for sha in shas}

    def commit_stats(self, token, repo, sha, **kw):
        self._enter("commit_stats", dict(kw, sha=sha))
        return self.stats

    def commit_on_branch(self, token, repo, branch, sha, **kw):
        self._enter("commit_on_branch", dict(kw, branch=branch, sha=sha))
        return branch in self.on_branch.get(sha, ())

    def merged_pull_requests(self, token, repo, *, since, after=None, first=100, **kw):
        self._enter("merged_pull_requests", dict(kw, since=since, after=after, first=first))
        return self._merged_page(after=after, first=first)

    def _merged_page(self, *, after, first):
        if self.pulls_page is not None:
            items, cursor = self.pulls_page
            return github.Page(tuple(items)[:first], cursor)
        if self.pulls_by_base is None:
            return github.Page((), None)
        everything = []
        for base, n in self.pulls_by_base.items():
            first_number = len(everything) + 1
            everything.extend(_merged(number=first_number + i, base=base, head=f"feat/{first_number + i}",
                                      sha=f"{base}{i}") for i in range(n))
        start = int(after or 0)
        end = start + first
        return github.Page(tuple(everything[start:end]), str(end) if end < len(everything) else None)

    def merged_pull_bases(self, token, repo, *, since, after=None, first=100, **kw):
        """The branch count's slim listing: the same pull requests `merged_pull_requests` would list, cut to what the
        real `github.merged_pull_bases` reads of each."""
        self._enter("merged_pull_bases", dict(kw, since=since, after=after, first=first))
        page = self._merged_page(after=after, first=first)
        return github.Page(tuple(github.PullBase(number=p.number, base_ref=p.base_ref, merged_at=p.merged_at,
                                                 updated_at=p.updated_at) for p in page.items), page.next_cursor)

    def branch_commits(self, token, repo, branch, *, since, after=None, first=50, **kw):
        self._enter("branch_commits", dict(kw, branch=branch, since=since, after=after, first=first))
        items, cursor = self.history
        return github.Page(tuple(items)[:first], cursor)

    def repository_tags(self, token, repo, *, after=None, first=100, **kw):
        self._enter("repository_tags", dict(kw, after=after, first=first))
        items, cursor = self.tags
        return github.Page(tuple(items)[:first], cursor)

    def core_budget(self, token, **kw):
        self._enter("core_budget", dict(kw))
        if isinstance(self.budget, list):
            return self.budget.pop(0) if len(self.budget) > 1 else self.budget[0]
        return self.budget

    def installed_repositories(self, token, **kw):
        self._enter("installed_repositories", dict(kw))
        return list(self.installed)

    # ---- the summary job's reads (the real ones are `github.pull_request_body`, `pull_request_files`, `commit_text`)
    def pull_request_body(self, token, repo, number, **kw):
        self._enter("pull_request_body", dict(kw, token=token, number=number))
        return self.pr_body

    def pull_request_files(self, token, repo, number, **kw):
        self._enter("pull_request_files", dict(kw, token=token, number=number))
        return tuple(self.pr_files)

    def commit_text(self, token, repo, sha, **kw):
        self._enter("commit_text", dict(kw, token=token, sha=sha))
        return self.commit


# --- builders -------------------------------------------------------------------------


def _merged(*, number: int, base: str, head: str, sha: Optional[str], author: Optional[str] = "ana",
            merged_by: Optional[str] = "mert", offset: Optional[int] = 60, **over) -> github.MergedPull:
    """A merged pull request as `github.merged_pull_request` reads one. `sha=None` is a merge with no merge commit."""
    fields: dict[str, Any] = dict(
        number=number, title="Tidy the widgets", author_login=author, merged_by_login=merged_by,
        merged_at=_MERGED_AT, updated_at=_MERGED_AT, base_ref=base, head_ref=head, cross_repository=False,
        merge_commit_sha=sha, changed_files=1, additions=2, deletions=1, paths=("src/widgets/a.py",),
        paths_complete=True, utc_offset=offset)
    fields.update(over)
    return github.MergedPull(**fields)


def _pulls(n: int, *, base: str) -> tuple[github.MergedPull, ...]:
    return tuple(_merged(number=i, base=base, head=f"feat/{i}", sha=f"p{i}") for i in range(1, n + 1))


_IDS = itertools.count(1)


def _delivery(kind: str, *, delivery_id: Optional[str] = None, event: Optional[str] = None,
              action: Optional[str] = None, body: bytes = b"{}", attempts: int = 1) -> queue.Delivery:
    """A `queue.Delivery` of one kind. Without a body it is a bare one, for a test that never reads it."""
    return queue.Delivery(delivery_id=delivery_id or f"fake-{next(_IDS)}", event=event, action=action, kind=kind,
                          body=body, signature_ok=True, received_at=datetime.now(timezone.utc), attempts=attempts)


def _pr_job(inst: int, repo_id: int, number: int, *, repo: str = _REPO) -> queue.Delivery:
    payload = _closed(inst, number=number, sha="head", merged=True, repository_id=repo_id)
    payload["repository"]["full_name"] = repo
    return _delivery(KIND_DIARY_PR, delivery_id=diary_pr_id(inst, repo_id, number), event="pull_request",
                     action="closed", body=json.dumps(payload).encode())


def _push_job(inst: int, repo_id: int, ref: str, commits: list[str], *, after: str, head: Optional[str] = None,
              deleted: bool = False, usernames: Optional[list[Optional[str]]] = None,
              pusher: Optional[str] = None, messages: Optional[dict[str, str]] = None,
              default_branch: str = "main", repo: str = _REPO, pushed_at: Optional[datetime] = None,
              head_timestamp: Optional[str] = None) -> queue.Delivery:
    """A push of `commits` to `ref`. `head` defaults to `after` and keeps the fixture's `head_commit.timestamp` unless
    `head_timestamp` is given; `pushed_at` replaces the fixture's `repository.pushed_at`, the time a live commit change
    is recorded at."""
    payload = copy.deepcopy(_PUSH)
    payload["installation"]["id"] = inst
    payload["repository"]["id"] = repo_id
    payload["repository"]["full_name"] = repo
    payload["repository"]["default_branch"] = default_branch
    payload["ref"] = ref
    payload["after"] = after
    payload["deleted"] = deleted
    payload["created"] = payload["forced"] = False
    if pushed_at is not None:
        payload["repository"]["pushed_at"] = int(pushed_at.timestamp())
    if pusher is not None:
        payload["sender"]["login"] = pusher
    template = payload["commits"][0]
    entries = []
    for i, sha in enumerate(commits):
        entry = copy.deepcopy(template)
        entry["id"] = sha
        entry["message"] = (messages or {}).get(sha, f"change {sha}")
        username = usernames[i] if usernames is not None else "ana"
        if username is None:
            entry["author"].pop("username", None)
        else:
            entry["author"]["username"] = username
        entries.append(entry)
    payload["commits"] = entries
    if deleted:
        payload["head_commit"] = None
    else:
        payload["head_commit"]["id"] = head or after
        if head_timestamp is not None:
            payload["head_commit"]["timestamp"] = head_timestamp
    return _delivery(KIND_DIARY_PUSH, delivery_id=f"diary-push-{next(_IDS)}", event="push",
                     body=json.dumps(payload).encode())


def _settle_job(inst: int, repo_id: int, *, after: str, n: int = 0, repo: str = _REPO,
                default_branch: str = "main") -> queue.Delivery:
    from diffox.service import diary_jobs
    return _delivery(KIND_DIARY_SETTLE, delivery_id=diary_settle_id(inst, repo_id, after, n), event="diary_settle",
                     body=diary_jobs.settle_body(installation_id=inst, repository_id=repo_id, repo=repo,
                                                 default_branch=default_branch, after=after, n=n))


def _start_job(inst: int, repository_ids: Optional[list[int]] = None) -> queue.Delivery:
    body = json.dumps({"installation": {"id": inst}, "repositories": repository_ids, "all": False}).encode()
    return _delivery(KIND_DIARY_START, delivery_id=diary_start_id(inst), event="diary_start", body=body)


def _chunk_job(inst: int, repo_id: int, *, repo: str = _REPO, default_branch: str = "main", chunk: int = 0,
               attempts: int = 1) -> queue.Delivery:
    body = json.dumps({"installation": {"id": inst},
                       "repository": {"id": repo_id, "full_name": repo, "default_branch": default_branch}}).encode()
    return _delivery(KIND_DIARY_BACKFILL, delivery_id=diary_backfill_id(inst, repo_id, chunk),
                     event="diary_backfill", body=body, attempts=attempts)


# --- running a job --------------------------------------------------------------------


def _status(db, installation_id: int, status: str) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, %s) "
               "ON CONFLICT (installation_id) DO UPDATE SET status = EXCLUDED.status",
               (installation_id, f"acct-{installation_id}", status))
    if status == "allowed":
        _hold_a_key(db, installation_id)


def _hold_a_key(db, installation_id: int) -> None:
    """THE ACCOUNT STORES ITS OWN ANTHROPIC KEY, as every account whose changes are summarised must (step 6 of the own-key
    program: a keyless account's summaries wait, `diary_summary.WAITS_FOR_KEY`, which is
    `test_one_gate_holds_keyless_work.py`'s subject). The row the key card leaves; nothing here opens it, so
    a summariser handed no reader of own keys calls the worker's client, as these tests' summarisers are."""
    db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
               "'v1.sealed.diary-test', 'Q7xa') ON CONFLICT (installation_id, provider) DO NOTHING", (installation_id,))


def _forget_the_key(db, installation_id: int) -> None:
    """An account that stores no key: the row `_hold_a_key` (or `_seed`) left, taken away."""
    db.execute("DELETE FROM provider_keys WHERE installation_id = %s", (installation_id,))


def _uninstalled(db, installation_id: int) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status, uninstalled_at) "
               "VALUES (%s, %s, 'allowed', now()) "
               "ON CONFLICT (installation_id) DO UPDATE SET uninstalled_at = now()",
               (installation_id, f"acct-{installation_id}"))


def _seed(db, installation_id: int = 7, repository_id: int = 501) -> None:
    """Make the installation `allowed`, storing its own key (`_hold_a_key`), and the repository's branches `main`/`dev`,
    fresh, when they have no row."""
    created = db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed') "
                         "ON CONFLICT (installation_id) DO NOTHING", (installation_id, f"acct-{installation_id}")).rowcount
    if created:
        _hold_a_key(db, installation_id)
    if diary_store.stored_branches(db, repository_id) is None:
        diary_store.store_branches(db, installation_id=installation_id, repository_id=repository_id,
                                   default_branch="main", diary_branch="dev", counted=None)


def _run(db, delivery: queue.Delivery, gh: _Gh, *, installation_id: int = 7, repository_id: int = 501) -> None:
    """Seed installation 7 as `allowed` and repository 501's branches as `main`/`dev` when they have no row, then run
    the job with a token that is always `t`."""
    from diffox.service import diary_jobs
    _seed(db, installation_id, repository_id)
    diary_jobs.run(db, delivery, token_for=lambda i: "t", gh=gh)


# --- reading rows ---------------------------------------------------------------------

_CHANGE_COLUMNS = ("kind", "state", "pr_number", "files_changed", "additions", "deletions", "author_login",
                   "merged_by_login", "utc_offset", "change_kind")


def _change(db, sha: str, repository_id: int = 501) -> Optional[dict[str, Any]]:
    row = db.execute(f"SELECT {', '.join(_CHANGE_COLUMNS)} FROM changes WHERE repository_id = %s AND sha = %s",
                     (repository_id, sha)).fetchone()
    return None if row is None else dict(zip(_CHANGE_COLUMNS, row))


def _release(db, sha: str, repository_id: int = 501) -> Optional[tuple[Optional[str], Optional[int]]]:
    row = db.execute("SELECT tag, pr_number FROM releases WHERE repository_id = %s AND sha = %s",
                     (repository_id, sha)).fetchone()
    return None if row is None else (row[0], row[1])


def _age(db, sha: str, seconds: Optional[int] = None, repository_id: int = 501) -> None:
    """Make a recorded change `seconds` older than it is: by default just past `PENDING_FOLD_S`, when it is due."""
    if seconds is None:
        seconds = diary.PENDING_FOLD_S + 1
    db.execute("UPDATE changes SET created_at = created_at - make_interval(secs => %s) "
               "WHERE repository_id = %s AND sha = %s", (seconds, repository_id, sha))


def _age_branches(db, repository_id: int, *, seconds: int) -> None:
    db.execute("UPDATE diary_branches SET derived_at = derived_at - make_interval(secs => %s) "
               "WHERE repository_id = %s", (seconds, repository_id))



# --- the backfill (Task 9) ------------------------------------------------------------

#: A moment one day ago: inside every backfill window.
_RECENT = datetime.now(timezone.utc) - timedelta(days=1)
Tag = github.Tag


def _pending(db, installation_id: int) -> None:
    _status(db, installation_id, "pending")


def _repo(repository_id: int, pushed_days_ago: Optional[int]) -> github.InstalledRepository:
    """A repository the installation reaches; `None` for one GitHub gave no push time."""
    pushed = None if pushed_days_ago is None else datetime.now(timezone.utc) - timedelta(days=pushed_days_ago)
    return github.InstalledRepository(id=repository_id, full_name=f"acme/r{repository_id}", default_branch="main",
                                      pushed_at=pushed)


def _hist(sha: str, *, pulls) -> github.BranchCommit:
    """A commit of a branch's history as `github.branch_commits` reads one."""
    return github.BranchCommit(sha=sha, subject=f"change {sha}", author_login="ana", author_name="Ana",
                               committed_at=_RECENT, utc_offset=60, pulls=tuple(pulls))


def _open(db, installation_id: int, repository_id: int, *, cursor=None, recorded: int = 0,
          state: str = "queued") -> None:
    """Seed what a backfill needs to run (the installation `allowed`, the branches `main`/`dev`, fresh) and then the
    `diary_backfills` row itself, with a ninety-day window, written directly."""
    _seed(db, installation_id, repository_id)
    db.execute(
        "INSERT INTO diary_backfills (installation_id, repository_id, repo, state, since, cursor, chunks, recorded) "
        "VALUES (%s, %s, %s, %s, now() - make_interval(days => %s), %s, 0, %s)",
        (installation_id, repository_id, _REPO, state, diary.BACKFILL_DAYS,
         None if cursor is None else cursor.dumps(), recorded))


def _chunk(db, installation_id: int, repository_id: int, gh: _Gh) -> dict[str, Any]:
    from diffox.service import diary_jobs
    return diary_jobs.backfill_chunk(db, installation_id=installation_id, repository_id=repository_id, repo=_REPO,
                                     default_branch="main", token="t", gh=gh)


def _backfilled(db, installation_id: int) -> list[int]:
    return [row[0] for row in db.execute(
        "SELECT repository_id FROM diary_backfills WHERE installation_id = %s ORDER BY repository_id",
        (installation_id,)).fetchall()]


def _backfill(db, installation_id: int, repository_id: int) -> Optional[diary_store.Backfill]:
    return diary_store.backfill_of(db, installation_id, repository_id)


def _cut(db, installation_id: int, repository_id: int) -> bool:
    return db.execute("SELECT cut FROM diary_backfills WHERE installation_id = %s AND repository_id = %s",
                      (installation_id, repository_id)).fetchone()[0]


def _error(db, installation_id: int, repository_id: int) -> Optional[str]:
    return db.execute("SELECT error FROM diary_backfills WHERE installation_id = %s AND repository_id = %s",
                      (installation_id, repository_id)).fetchone()[0]


def _jobs(db, like: str) -> list[tuple[str, str]]:
    """`(delivery_id, kind)` of the queued rows whose id matches `like`, by id."""
    return [(row[0], row[1]) for row in db.execute(
        "SELECT delivery_id, kind FROM webhook_deliveries WHERE delivery_id LIKE %s ORDER BY delivery_id",
        (like,)).fetchall()]


def _changes(db, repository_id: int) -> list[dict[str, Any]]:
    rows = db.execute("SELECT sha, kind, state, source FROM changes WHERE repository_id = %s ORDER BY sha",
                      (repository_id,)).fetchall()
    return [dict(zip(("sha", "kind", "state", "source"), row)) for row in rows]


def _body(db, delivery_id: str) -> bytes:
    """The stored body of one queued row."""
    return bytes(db.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = %s", (delivery_id,)).fetchone()[0])


def _as_queued(db, delivery_id: str) -> queue.Delivery:
    """A job as the product's own writer stored it, read back from `webhook_deliveries`: a test that runs this checks
    the fake's idea of a body against the real one."""
    row = db.execute("SELECT event, action, kind, body FROM webhook_deliveries WHERE delivery_id = %s",
                     (delivery_id,)).fetchone()
    assert row is not None, f"no queued row {delivery_id}"
    return _delivery(row[2], delivery_id=delivery_id, event=row[0], action=row[1], body=bytes(row[3]))


# --- the fake model (the summary job, Task 6) ------------------------------------------

@dataclass(frozen=True)
class Said:
    """What a scripted call answers: the reply text, the tokens the vendor would have counted, and whether a first key's
    refusal was answered by the backup (the real client then leaves a cost-0.0 `error` row BEFORE the answering one)."""

    text: str
    input_tokens: int
    output_tokens: int
    stop_reason: str = "end_turn"
    failed_over: bool = False
    #: The call was billed and the model wrote no text (`llm.TruncatedResponse`, raised by `complete_text` after the row is in).
    truncated: bool = False


@dataclass(frozen=True)
class Died:
    """A call that died with `error`. `opened` is a stream that had opened first: the real client marks such an error
    (`llm.client.stream_opened`) and its row says nothing was measured (no tokens, no cost) because the vendor may have billed."""

    error: BaseException
    opened: bool = False


def usage_row(model: Optional[str], max_tokens: Optional[int], *, input_tokens: Optional[int] = None,
              output_tokens: Optional[int] = None, stop_reason: Optional[str] = None, outcome: str = "ok",
              reason: Optional[str] = None, unmeasured: bool = False) -> dict[str, Any]:
    """A usage row with exactly the keys `llm.client.LLMClient._row` writes (a test compares the two key sets) and its
    arithmetic: `input` is the whole prompt, and the cost is `llm.client.call_cost`'s. A call refused before its stream
    opened is zero tokens at a cost of 0.0, as the real row has it; one lost after it opened (`unmeasured`) has no figures at all.

    `stage` AND `label` ARE READ OFF THE CALLING THREAD'S CONTEXT, AS THE REAL ROW READS THEM (`call_stage.current_stage`,
    `current_label`): what the caller opened with `call_stage.stage(...)` and `call_stage.label(...)` around its call, and
    `unknown` and `None` outside any. A fake that wrote `None` for both was a row `llm_calls.stage` (NOT NULL) refuses, and a
    test that wanted to see which stage or label a call carried had to patch the fake itself."""
    if unmeasured:
        row = usage_row(model, max_tokens, outcome=outcome, reason=reason)
        row.update(input=None, output=None, uncached_input=None, cache_write=None, cache_read=None, cached=None, cost=None,
                   cost_source="missing")
        return row
    refused = input_tokens is None
    uncached, out = (0, 0) if refused else (input_tokens, output_tokens)
    cost = llm_client.call_cost(model, uncached=uncached, cache_write=0, cache_read=0, output=out)
    return {
        "model": model, "provider": "anthropic", "key_name": "ANTHROPIC_API_KEY", "served": None if refused else model,
        "input": uncached, "output": out, "thoughts": None, "cached": 0, "uncached_input": uncached, "cache_write": 0,
        "cache_read": 0, "finish": stop_reason, "stop_reason": stop_reason, "blocks": [] if refused else ["text"],
        "max_tokens": max_tokens, "effort": None, "stage": current_stage(), "label": current_label(),
        "cost_source": "table" if cost is not None else "missing", "cost": cost, "seconds": 0.5, "started_at": 0.0,
        "attempt": 0, "slept": None, "outcome": outcome, "reason": reason,
    }


class _Model:
    """A client with the two things the summary job uses, `complete_text` and `usage`, and nothing more.

    The script is a list of steps, answered in turn: a `Said` is a reply, an exception (or a `Died`) is raised after the `error`
    row the real client leaves for a dead call. A call beyond the script is an `IndexError`, so a test that expects two calls and
    gets three fails where it happened. `calls` keeps what each call was asked and `rows` every usage row ever appended: the
    client's own `usage` list is the job's to trim, so a test reads these two and never depends on it surviving."""

    def __init__(self, *script) -> None:
        self._script = list(script)
        self.usage: list[dict[str, Any]] = []
        self.rows: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []

    def _append(self, row: dict[str, Any]) -> None:
        self.usage.append(row)
        self.rows.append(row)

    def complete_text(self, *, system, user, model=None, effort=None, cache_prefix=None, cache_user=False, think=True,
                      max_tokens=None) -> str:
        self.calls.append(dict(system=system, user=user, model=model, effort=effort, think=think, max_tokens=max_tokens))
        step = self._script.pop(0)
        if isinstance(step, Died):
            if step.opened:
                setattr(step.error, llm_client._OPENED, True)
            self._append(usage_row(model, max_tokens, outcome="error", reason=type(step.error).__name__,
                                   unmeasured=step.opened))
            raise step.error
        if isinstance(step, BaseException):
            self._append(usage_row(model, max_tokens, outcome="error", reason=type(step).__name__))
            raise step
        if step.failed_over:
            self._append(usage_row(model, max_tokens, outcome="error", reason="PermissionDeniedError"))
        self._append(usage_row(model, max_tokens, input_tokens=step.input_tokens, output_tokens=step.output_tokens,
                               stop_reason=step.stop_reason))
        if step.truncated:
            raise llm_client.TruncatedResponse("response carried no text block")
        return step.text


def _summariser(model: Optional[_Model] = None, *, default_lang: str = "en", clock=None):
    """A `Summariser` over `model`, with a count of how often it was asked to build the client; `clock` replaces the real one."""
    from diffox.service.diary_summary_job import Summariser

    built: list[int] = []

    def client_for():
        built.append(1)
        if model is None:
            raise AssertionError("the client was built, and this test says no call may be made")
        return model

    summariser = Summariser(client_for=client_for, default_lang=default_lang, **({} if clock is None else {"clock": clock}))
    summariser.built = built
    return summariser
