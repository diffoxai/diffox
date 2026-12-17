"""Where a summary is queued (P2 plan, Task 7), against a real Postgres: the four hooks of `diary_jobs`, admission's catch-up and
the hourly one.

No model and no GitHub beyond the one diary fake: a hook reads the database and queues a row, and every assertion here is about the
rows that result, read by their id (`diary-summary:{installation}:{repository}:{sha}:{kind}`) or by `(repository_id, sha)`. This
file's installations and repositories are its own, because a test database may hold other files' committed rows and a whole-table
count would say nothing about this test's.

A test that expects NO job carries a positive control: the same pipeline, over a change that qualifies, queues one. A test that
expects nothing can pass because the fixture never reached the gate.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import diary, diary_jobs, diary_store, diary_summary, diary_summary_job, preferences, records  # noqa: E402
from diffox.service.diary_jobs import Cursor  # noqa: E402
from diffox.service.diary_store import Change  # noqa: E402
from diffox.service.diary_summary_job import queue_summary, queue_unsummarised  # noqa: E402
from diffox.service.identity import diary_summary_id  # noqa: E402
from diffox.service.states import KIND_DIARY_SUMMARY  # noqa: E402
from tests.service.diary_fakes import (  # noqa: E402
    P, _age, _body, _chunk, _hist, _job, _jobs, _merged, _open, _pr_job, _pulls, _push_job, _REPO, _run, _seed,
    _backfilled, _hold_a_key, _repo, _settle_job, _start_job, _status,
)

#: This file's own ids, and a second account and repository for a control that must not share a status or a preference.
I, R = 15_001, 15_501
I2, R2 = 15_002, 15_502
_T = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def _id(sha: str, kind: str = "pr", *, installation: int = I, repository: int = R) -> str:
    return diary_summary_id(installation, repository, sha, kind)


def _queued(db, sha: str, kind: str = "pr", *, installation: int = I, repository: int = R) -> bool:
    return _job(db, _id(sha, kind, installation=installation, repository=repository)) is not None


def _ledger(db, sha: str, kind: str = "pr", *, repository: int = R) -> list[tuple]:
    """`(attempt, outcome, reason, lang, source)` of this change's ledger rows."""
    return db.execute("SELECT attempt, outcome, reason, lang, source FROM summary_calls "
                      "WHERE repository_id = %s AND sha = %s AND row_kind = %s ORDER BY call_id",
                      (repository, sha, kind)).fetchall()


def _write(db, sha: str, kind: str = "pr", *, installation: int = I, repository: int = R, repo: str = _REPO,
           **over) -> Change:
    """A final change of this file's own, written straight to the diary (the hooks are not what is under test here)."""
    _seed(db, installation, repository)
    change = Change(
        installation_id=installation, repository_id=repository, repo=repo, sha=sha, branch="dev", kind=kind,
        state="final", source="live", pr_number=12 if kind == "pr" else None, pending_pr=None, title="Tidy the widgets",
        author_login="ana", author_name="Ana", author_is_bot=False, merged_by_login="mert", occurred_at=_T,
        utc_offset=60, files_changed=2, additions=3, deletions=1, paths=("src/widgets/a.py",), change_kind="other",
        review_id=None)
    change = replace(change, **over)
    assert diary_store.write_change(db, change)
    return change


def _queue(db, change: Change) -> bool:
    return queue_summary(db, installation_id=change.installation_id, repository_id=change.repository_id, sha=change.sha,
                         row_kind=change.kind)


def _pr(db, gh, number: int, sha: str, *, installation: int = I, repository: int = R, **over) -> None:
    gh.pull = _merged(number=number, base="dev", head=f"feat/{number}", sha=sha, **over)
    _run(db, _pr_job(installation, repository, number), gh, installation_id=installation, repository_id=repository)


def _waiting(db, installation: int, repository: int) -> set[str]:
    """The shas `unsummarised` offers for one repository of an installation."""
    return {t.sha for t in diary_store.unsummarised(db, installation, limit=diary.SUMMARY_CEILING_PER_INSTALLATION)
            if t.repository_id == repository}


# --- a merged pull request ---------------------------------------------------------------------------------------------


def test_a_merged_pull_request_queues_one_summary_with_ids_only(db, gh):
    _pr(db, gh, 12, "m1")
    assert _job(db, f"diary-summary:{I}:{R}:m1:pr") == (KIND_DIARY_SUMMARY, "pending", "diary_summary")
    body = _body(db, _id("m1"))
    assert json.loads(body) == {"installation": {"id": I}, "repository": {"id": R, "full_name": _REPO}, "sha": "m1",
                                "row_kind": "pr"}
    # The control: the title is in the diary row the job reads, so its absence from the body is a choice and not an accident.
    assert db.execute("SELECT title FROM changes WHERE repository_id = %s AND sha = 'm1'", (R,)).fetchone() == (
        "Tidy the widgets",)
    assert b"Tidy" not in body


def test_a_redelivered_pull_request_queues_one_summary(db, gh):
    _pr(db, gh, 13, "m2")
    assert _queued(db, "m2")  # the control: the first delivery queued it
    _pr(db, gh, 13, "m2")
    assert [row[0] for row in _jobs(db, f"diary-summary:{I}:{R}:m2:%")] == [_id("m2")]


@pytest.mark.parametrize("case, installation_status, over, reason", [
    ("a bot", "allowed", dict(author="dependabot[bot]"), "automatic"),
    ("a zero-file merge", "allowed", dict(changed_files=0, head="chore/absorb-main"), "automatic"),
    ("a pending installation", "pending", {}, None),
    ("a switched-off repository", "allowed", {}, "reviews_off"),
])
def test_nothing_is_queued_for_a_bot_a_zero_file_merge_a_pending_installation_or_a_switched_off_repository(
        db, gh, case, installation_status, over, reason):
    _status(db, I, installation_status)
    _seed(db, I, R)
    if reason == "reviews_off":
        assert preferences.set_repository(db, I, _REPO, {"mode": "manual", "product": "inherit"}, repository_id=R)
    over = dict(over)
    head = over.pop("head", "feat/x")
    gh.pull = _merged(number=20, base="dev", head=head, sha="n1", **over)
    _run(db, _pr_job(I, R, 20), gh, installation_id=I, repository_id=R)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = %s AND sha = 'n1'", (R,)).fetchone() == (1,), (
        f"{case}: the change was not recorded, so nothing here reached the queue's gate")
    assert not _queued(db, "n1"), case
    assert [row[1:3] for row in _ledger(db, "n1")] == ([("skipped", reason)] if reason else []), case

    # The control: the same pipeline over an account that is allowed and a change that qualifies queues its job.
    _seed(db, I2, R2)
    _pr(db, gh, 21, "n2", installation=I2, repository=R2)
    assert _queued(db, "n2", installation=I2, repository=R2)


def test_a_release_marker_is_never_queued(db, gh):
    gh.pull = _merged(number=40, base="main", head="dev", sha="r1")
    _run(db, _pr_job(I, R, 40), gh, installation_id=I, repository_id=R)
    assert db.execute("SELECT count(*) FROM releases WHERE repository_id = %s AND sha = 'r1'", (R,)).fetchone() == (1,)
    assert not _queued(db, "r1") and _ledger(db, "r1") == []
    _pr(db, gh, 41, "r2")  # the control
    assert _queued(db, "r2")


def test_a_pull_request_over_a_commit_row_queues_the_pr_kinds_job(db, gh):
    commit = _write(db, "o1", "commit")
    assert _queue(db, commit) and _queued(db, "o1", "commit")
    assert not _queued(db, "o1", "pr")  # the control: the sha is known and the pull request's id is not
    _pr(db, gh, 14, "o1")
    assert _queued(db, "o1", "pr"), "the pull request's id is new although the sha is not"
    assert db.execute("SELECT kind FROM changes WHERE repository_id = %s AND sha = 'o1'", (R,)).fetchone() == ("pr",)


# --- a push, and the settle that makes it final -------------------------------------------------------------------------


def test_a_pushed_commit_is_queued_when_the_settle_makes_it_final_and_not_before(db, gh):
    gh.assoc = {"c1": (), "c2": ()}
    _run(db, _push_job(I, R, "refs/heads/dev", ["c1", "c2"], after="c2"), gh, installation_id=I, repository_id=R)
    row = db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = 'c1'", (R,)).fetchone()
    assert row == ("pending",)
    assert not _queued(db, "c1", "commit"), "a pending commit is not a change yet"
    _run(db, _settle_job(I, R, after="c2"), gh, installation_id=I, repository_id=R)  # too early: nothing is due
    assert not _queued(db, "c1", "commit")
    _age(db, "c1", repository_id=R)
    _age(db, "c2", repository_id=R)
    _run(db, _settle_job(I, R, after="c2"), gh, installation_id=I, repository_id=R)
    assert db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = 'c1'", (R,)).fetchone() == ("final",)
    assert _queued(db, "c1", "commit") and _queued(db, "c2", "commit")
    assert json.loads(_body(db, _id("c1", "commit")))["row_kind"] == "commit"


def test_a_commit_folded_into_its_pull_request_queues_only_the_pull_requests(db, gh):
    gh.assoc = {"f1": (P(15, False, "dev", "feat/f"),)}  # the PR is not merged yet: the race
    _run(db, _push_job(I, R, "refs/heads/dev", ["f1"], after="f1"), gh, installation_id=I, repository_id=R)
    assert db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = 'f1'", (R,)).fetchone() == ("pending",)
    _pr(db, gh, 15, "mf")
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = %s AND sha = 'f1'", (R,)).fetchone() == (0,)
    assert _queued(db, "mf", "pr") and not _queued(db, "f1", "commit")


def test_a_commit_a_pull_request_took_over_gets_no_job_of_the_commit_kind(db):
    taken = _write(db, "t1", "pr")  # the row at this sha is a pull request's now
    assert not queue_summary(db, installation_id=I, repository_id=R, sha="t1", row_kind="commit")
    assert not _queued(db, "t1", "commit") and _ledger(db, "t1", "commit") == []
    assert _queue(db, taken) and _queued(db, "t1", "pr")  # the control: as the kind it is, the change qualifies


def test_a_row_that_belongs_to_another_installation_is_not_the_callers_to_queue(db):
    change = _write(db, "y1")
    assert not queue_summary(db, installation_id=I2, repository_id=R, sha="y1", row_kind="pr")
    assert not _queued(db, "y1") and not _queued(db, "y1", installation=I2) and _ledger(db, "y1") == []
    assert _queue(db, change) and _queued(db, "y1")  # the control: the installation the row names queues it


# --- the backfill -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("phase, row_kind", [(None, "pr"), ("commits:diary", "commit")])
def test_a_backfill_chunk_queues_a_job_per_change(db, gh, phase, row_kind):
    _open(db, I, R, cursor=None if phase is None else Cursor(phase, None))
    if row_kind == "pr":
        gh.pulls_page = _pulls(3, base="dev"), None
        shas = ["p1", "p2", "p3"]
    else:
        gh.history = [_hist(sha, pulls=()) for sha in ("h1", "h2", "h3")], None
        shas = ["h1", "h2", "h3"]
    _chunk(db, I, R, gh)
    assert [db.execute("SELECT source FROM changes WHERE repository_id = %s AND sha = %s", (R, sha)).fetchone()
            for sha in shas] == [("backfill",)] * 3
    assert all(_queued(db, sha, row_kind) for sha in shas)


def test_a_backfill_chunk_queues_nothing_once_the_ledger_is_at_the_ceiling_and_writes_a_skip_per_change(db, gh):
    """It names what the QUEUE can show: the decision counts calls made, so a ledger at the installation's ceiling is refused
    at queue time. A job that was queued before the ceiling was reached and runs past it is the job's own skip
    (`test_a_job_past_the_installation_ceiling_writes_a_skip_and_makes_no_call`)."""
    _open(db, I, R, cursor=Cursor("commits:diary", None))
    gh.history = [_hist(sha, pulls=()) for sha in ("u1", "u2")], None
    _chunk(db, I, R, gh)
    assert _queued(db, "u1", "commit") and _queued(db, "u2", "commit")  # the control: under the ceiling, the same chunk queues

    other = R + 100  # a repository of its own, so only the installation's ceiling is reached
    db.execute("INSERT INTO summary_calls (installation_id, repository_id, sha, row_kind, source, attempt, outcome, "
               "input_tokens) SELECT %s, %s, 'seed-' || g, 'pr', 'backfill', 1, 'ok', 100 FROM generate_series(1, %s) g",
               (I, other, diary.SUMMARY_CEILING_PER_INSTALLATION))
    second = R + 1
    _open(db, I, second, cursor=Cursor("commits:diary", None))
    gh.history = [_hist(sha, pulls=()) for sha in ("v1", "v2")], None
    _chunk(db, I, second, gh)
    for sha in ("v1", "v2"):
        assert db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = %s", (second, sha)).fetchone() == (
            "final",), "the change was recorded"
        assert not _queued(db, sha, "commit", repository=second)
        assert _ledger(db, sha, "commit", repository=second) == [(0, "skipped", "ceiling_installation", None, "backfill")]


# --- a skip written at queue time ---------------------------------------------------------------------------------------


def test_a_switched_off_repositorys_rows_get_a_skip_at_queue_time_and_are_not_offered_again(db):
    off = [_write(db, f"a{i}", occurred_at=_T + timedelta(minutes=i)) for i in range(3)]
    assert preferences.set_repository(db, I, _REPO, {"mode": "manual", "product": "inherit"}, repository_id=R)
    on = _write(db, "b1", repository=R + 1, repo="acme/gadgets")
    assert _waiting(db, I, R) == {c.sha for c in off}  # the control: offered before the queue decides
    assert queue_unsummarised(db, I) == 1
    assert _queued(db, "b1", repository=R + 1) and on.repository_id == R + 1
    for change in off:
        assert _ledger(db, change.sha) == [(0, "skipped", "reviews_off", None, "live")]
        assert not _queued(db, change.sha)
    assert _waiting(db, I, R) == set()
    assert queue_unsummarised(db, I) == 0
    assert [len(_ledger(db, c.sha)) for c in off] == [1, 1, 1], "asked again, the queue wrote nothing more"


def test_a_second_queue_time_decision_for_a_change_writes_nothing(db):
    change = _write(db, "s1")
    assert preferences.set_repository(db, I, _REPO, {"mode": "manual", "product": "inherit"}, repository_id=R)
    assert not _queue(db, change)
    assert _ledger(db, "s1") == [(0, "skipped", "reviews_off", None, "live")]
    assert preferences.set_repository(db, I, _REPO, {"mode": "automatic", "product": "inherit"}, repository_id=R)
    assert not _queue(db, change), "the ledger already told this change's story"
    assert _ledger(db, "s1") == [(0, "skipped", "reviews_off", None, "live")] and not _queued(db, "s1")


def test_a_catch_up_pass_queues_one_pass_worth_and_the_next_pass_the_rest(db):
    """A burst is paced: the installation's whole backlog is not queued in one pass, the newest are, and what is left is offered
    again (the hourly tick picks the same installation while it has rows)."""
    extra = 5
    assert diary.SUMMARY_CATCH_UP_PER_PASS <= diary.SUMMARY_CEILING_PER_INSTALLATION, "a pass never reads past the ceiling"
    total = diary.SUMMARY_CATCH_UP_PER_PASS + extra
    for i in range(total):
        _write(db, f"b{i:04d}", occurred_at=_T + timedelta(minutes=i))
    assert len(_waiting(db, I, R)) == total, "positive control: every change is waiting"
    assert queue_unsummarised(db, I) == diary.SUMMARY_CATCH_UP_PER_PASS
    left = _waiting(db, I, R)
    assert left == {f"b{i:04d}" for i in range(extra)}, "the newest were queued first, the oldest are left"
    assert diary_store.installation_awaiting_summaries(db) == I, "the hourly tick names the installation again"
    assert diary_jobs.queue_summary_catch_up(db) == extra, "and the hourly tick queues the rest"
    assert _waiting(db, I, R) == set()


def test_a_pending_installations_rows_get_no_row_and_are_returned_after_admission(db):
    _status(db, I2, "pending")
    rows = [_write(db, f"q{i}", installation=I2, repository=R2) for i in range(2)]
    assert queue_unsummarised(db, I2) == 0
    assert all(_ledger(db, c.sha, repository=R2) == [] and not _queued(db, c.sha, installation=I2, repository=R2)
               for c in rows)
    assert _waiting(db, I2, R2) == {c.sha for c in rows}, "still offered"
    _status(db, I2, "allowed")
    assert queue_unsummarised(db, I2) == 2
    assert all(_queued(db, c.sha, installation=I2, repository=R2) for c in rows)


# --- admission ----------------------------------------------------------------------------------------------------------


def test_admission_queues_the_rows_recorded_while_pending(db, gh):
    _status(db, I2, "pending")
    _seed(db, I2, R2)
    _pr(db, gh, 30, "w1", installation=I2, repository=R2)
    assert db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = 'w1'", (R2,)).fetchone() == ("final",)
    assert not _queued(db, "w1", installation=I2, repository=R2), "recorded while pending: nothing queued, nothing written"
    assert _ledger(db, "w1", repository=R2) == []
    tried = _write(db, "w2", installation=I2, repository=R2)  # a change the ledger already holds
    diary_store.record_call(db, diary_store.summary_target(db, R2, "w2", "pr"), attempt=0, outcome="skipped",
                            reason="reviews_off")
    summarised = _write(db, "w3", installation=I2, repository=R2)  # a change that has its sentence
    db.execute("UPDATE changes SET summary = 'Tidied the widgets.' WHERE repository_id = %s AND sha = %s",
               (R2, summarised.sha))
    records.set_status(db, I2, "allowed")
    _hold_a_key(db, I2)  # its summaries wait for the account's own key as well (`diary_store`, the one gate)
    gh.installed = []
    _run(db, _start_job(I2), gh, installation_id=I2, repository_id=R2)
    assert _queued(db, "w1", installation=I2, repository=R2), "admission's start caught the pending row up"
    assert not _queued(db, tried.sha, installation=I2, repository=R2)
    assert not _queued(db, summarised.sha, installation=I2, repository=R2)


# --- the hourly catch-up ------------------------------------------------------------------------------------------------


def test_the_catch_up_queues_one_installation_per_tick(db):
    first, second = I, I2
    for installation, repository in ((first, R), (second, R2)):
        for i in range(2):
            _write(db, f"k{i}", installation=installation, repository=repository)

    def jobs(installation: int) -> int:
        return len(_jobs(db, f"diary-summary:{installation}:%"))

    served, ticks = [], 0
    for ticks in range(1, 60):  # a database with other files' committed accounts may serve those first
        before = {i: jobs(i) for i in (first, second)}
        queued = diary_jobs.queue_summary_catch_up(db)
        gained = [i for i in (first, second) if jobs(i) > before[i]]
        if gained:
            assert queued == 2
            served.append(gained)
        if queued == 0:
            break
    else:
        pytest.fail("the catch-up never ran out of installations to serve")
    assert served == [[first], [second]], "one installation per tick, the lower id first"
    assert ticks > 2 and jobs(first) == jobs(second) == 2
    assert diary_jobs.queue_summary_catch_up(db) == 0, "the tick after the last installation's has nothing to queue"
    assert jobs(first) == jobs(second) == 2


def test_a_catch_up_that_fails_is_a_savepoint_and_a_journal_line_and_leaves_the_rest_of_the_tick_alone(db, monkeypatch,
                                                                                                          capsys):
    _write(db, "z1")
    marker = "diary-summary:marker-before-the-catch-up"
    assert records.queue_diary_job(db, marker, event="diary_summary", action=None, kind=KIND_DIARY_SUMMARY,
                                   state="pending", body=b"{}", installation_id=I)

    def broken(conn, installation_id, **_):
        conn.execute("SELECT 1/0")  # a database error aborts the transaction unless something holds a savepoint

    with monkeypatch.context() as patched:
        patched.setattr(diary_jobs, "_queue_unsummarised", broken)
        patched.setattr(diary_store, "installation_awaiting_summaries", lambda conn, **_: I)
        assert diary_jobs.queue_summary_catch_up(db) is None, "a failed pass is not the same record as an empty one"
    assert "diary summary catch-up: FAILED (DivisionByZero)" in capsys.readouterr().out
    assert _job(db, marker) is not None, "what the tick wrote before the pass survived it"
    assert db.execute("SELECT 1").fetchone() == (1,), "the transaction is usable: the next errand runs"
    assert diary_jobs.queue_summary_catch_up(db) is not None  # the control: nothing about the pass itself was broken


# --- a summary never blocks recording -----------------------------------------------------------------------------------


def _breaks(conn, *_, **__):
    """A queue that fails the way a database fails: a statement error, which aborts the transaction unless a savepoint holds it."""
    conn.execute("SELECT 1/0")


def test_a_hook_that_fails_leaves_the_change_recorded_says_so_and_the_catch_up_queues_it(db, gh, monkeypatch, capsys):
    with monkeypatch.context() as patched:
        patched.setattr(diary_summary_job, "queue_summary", _breaks)
        _pr(db, gh, 50, "x50")
    err = capsys.readouterr().err
    assert db.execute("SELECT state FROM changes WHERE repository_id = %s AND sha = 'x50'", (R,)).fetchone() == ("final",)
    assert f"diffox: diary summary queue FAILED (DivisionByZero) {_REPO} x50" in err
    assert not _queued(db, "x50") and _ledger(db, "x50") == [], "nothing was written for it: the catch-up offers it again"
    assert queue_unsummarised(db, I) >= 1 and _queued(db, "x50")  # the control, and the backstop


def test_a_failed_catch_up_after_admission_still_leaves_the_backfill_started(db, gh, monkeypatch, capsys):
    _status(db, I2, "pending")
    _seed(db, I2, R2)
    records.set_status(db, I2, "allowed")
    gh.installed = [_repo(R2, pushed_days_ago=1)]
    with monkeypatch.context() as patched:
        patched.setattr(diary_summary_job, "queue_unsummarised", _breaks)
        _run(db, _start_job(I2), gh, installation_id=I2, repository_id=R2)
    assert _backfilled(db, I2) == [R2], "the admitted installation's backfill was started"
    assert f"diffox: diary summary queue FAILED (DivisionByZero) installation:{I2} catch-up" in capsys.readouterr().err


def test_a_catch_up_whose_pass_fails_in_the_wrapper_is_a_none_and_a_line(db, monkeypatch, capsys):
    _write(db, "z2")
    with monkeypatch.context() as patched:
        patched.setattr(diary_summary_job, "queue_unsummarised", _breaks)
        patched.setattr(diary_store, "installation_awaiting_summaries", lambda conn, **_: I)
        assert diary_jobs.queue_summary_catch_up(db) is None
    assert f"installation:{I} catch-up" in capsys.readouterr().err
    assert db.execute("SELECT 1").fetchone() == (1,)


def test_one_poison_row_does_not_starve_the_rows_behind_it(db, monkeypatch, capsys):
    rows = [_write(db, f"e{i}", occurred_at=_T + timedelta(minutes=i)) for i in range(3)]  # e2 is the newest: read first
    real = diary_summary_job.queue_summary

    def poisoned(conn, **kw):
        if kw["sha"] == "e2":
            conn.execute("SELECT 1/0")
        return real(conn, **kw)

    with monkeypatch.context() as patched:
        patched.setattr(diary_summary_job, "queue_summary", poisoned)
        assert queue_unsummarised(db, I) == 2
    assert f"diffox: diary summary queue FAILED (DivisionByZero) {_REPO} e2" in capsys.readouterr().err
    assert [_queued(db, c.sha) for c in rows] == [True, True, False]


def test_every_reason_decide_can_return_is_decided_at_queue_or_is_about_the_installation():
    """A reason `decide` gains later must fail HERE and not loop: a change refused for a reason in neither set writes no skip row,
    so the catch-up would offer it again every hour for ever."""
    decided_by_decide = set(diary_summary.SKIP_REASONS) - {"no_files", "no_patch"}  # those two are the job's, after it has read
    about_the_installation = {"not_installed", "pending", "blocked"}
    assert set(diary_summary_job._DECIDED_AT_QUEUE) | about_the_installation == decided_by_decide
    assert not set(diary_summary_job._DECIDED_AT_QUEUE) & about_the_installation
