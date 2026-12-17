"""The diary's backfill against a real Postgres: ninety days of history, fifty at a time, from admission on.

What is asserted is the rows a chunk leaves (`changes`, `releases`, `diary_backfills`) and the jobs it queues, with
GitHub replaced by the one fake in `diary_fakes.py`. Each test names the behaviour it guards and fails when that
behaviour is removed from `diffox.service.diary_jobs` or `diffox.service.records`.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import diary, diary_jobs, diary_store, github, queue, records  # noqa: E402
from diffox.service.diary_jobs import Cursor, ensure_branches, request_backfill, start  # noqa: E402
from diffox.service.identity import diary_backfill_id, diary_start_id  # noqa: E402
from diffox.service.states import DIARY_KINDS, KIND_DIARY_BACKFILL  # noqa: E402
from diffox.service.diary_store import write_release  # noqa: E402
from tests.service.diary_fakes import (  # noqa: E402
    BUDGET, _RECENT, P, Tag, _age_branches, _as_queued, _backfill, _backfilled, _body, _change, _changes, _chunk, _chunk_job, _cut,
    _delivery, _error, _hist, _job, _jobs, _merged, _open, _pending, _pulls, _push_job, _release, _repo, _run, _seed,
    _start_job, _status, _uninstalled,
)

#: File-unique installation ids, because a test database accumulates rows that a rollback does not take back.
_PENDING = 13_001
_MOVED = 13_002


def test_approval_queues_the_diary_s_start(db):
    _pending(db, _PENDING)
    records.approve(db, _PENDING)
    assert _jobs(db, f"diary-start:{_PENDING}%") == [(f"diary-start:{_PENDING}", "diary_start")]


def test_an_approval_that_changes_no_row_queues_no_start(db):
    assert records.approve(db, 13_099) == 0  # no such installation
    assert _jobs(db, "diary-start:13099%") == []


def test_a_move_into_allowed_queues_the_start_and_staying_allowed_does_not(db):
    _pending(db, _MOVED)
    records.set_status(db, _MOVED, "allowed")
    assert _jobs(db, f"diary-start:{_MOVED}%") == [(f"diary-start:{_MOVED}", "diary_start")]
    db.execute("DELETE FROM webhook_deliveries WHERE delivery_id = %s", (f"diary-start:{_MOVED}",))
    records.set_status(db, _MOVED, "allowed")  # no transition
    assert _jobs(db, f"diary-start:{_MOVED}%") == []


def test_blocking_an_installation_queues_no_start(db):
    _status(db, 13_003, "allowed")
    records.set_status(db, 13_003, "blocked")
    assert _jobs(db, "diary-start:13003%") == []
    records.set_status(db, 13_003, "pending")
    assert _jobs(db, "diary-start:13003%") == []
    records.set_status(db, 13_003, "allowed")  # the control: the move back into allowed is a start
    assert _jobs(db, "diary-start:13003%") == [("diary-start:13003", "diary_start")]


_BLOCKED_KINDS = 13_004
_BLOCKED_CHUNK = 13_005
_BLOCKED_START = 13_006
_APPROVED_AGAIN = 13_007


def test_a_block_refuses_the_installation_s_waiting_reviews_and_leaves_every_diary_job_to_stop_itself(db):
    """`set_status(blocked)` refuses what was accepted, but a diary job is not refused there: it runs, meets the status
    gate and stops itself (a chunk marks its backfill `stopped`). A refused chunk is never claimed, so its backfill
    would read `running` for ever. The review rows beside them are the control: the sweep ran, and a NULL kind is a
    review (`states.REVIEWED_KINDS`)."""
    inst = _BLOCKED_KINDS
    _status(db, inst, "allowed")
    for kind in DIARY_KINDS:
        assert records.queue_diary_job(db, f"block-test:{inst}:{kind}", event=kind, action=None, kind=kind,
                                       state="pending", body=b"{}", installation_id=inst)
    db.execute("INSERT INTO webhook_deliveries (delivery_id, event, kind, body, signature_ok, state, installation_id, "
               "received_at) VALUES (%(r)s, 'pull_request', 'review', ''::bytea, true, 'pending', %(i)s, now()), "
               "(%(n)s, 'pull_request', NULL, ''::bytea, true, 'pending', %(i)s, now())",
               {"r": f"block-test:{inst}:review", "n": f"block-test:{inst}:null", "i": inst})
    records.set_status(db, inst, "blocked")
    assert {kind: _job(db, f"block-test:{inst}:{kind}")[1] for kind in DIARY_KINDS} == dict.fromkeys(
        DIARY_KINDS, "pending")
    assert [_job(db, f"block-test:{inst}:{k}")[1] for k in ("review", "null")] == ["not_allowed", "not_allowed"]


def test_a_block_leaves_a_waiting_chunk_to_stop_its_backfill_and_the_hourly_resume_runs_it_again(db, gh):
    inst, repo_id = _BLOCKED_CHUNK, 601
    _open(db, inst, repo_id, state="running", cursor=Cursor("commits:diary", "H1"), recorded=20)
    assert diary_jobs._queue_chunk(db, installation_id=inst, repository_id=repo_id, repo="acme/widgets",
                                   default_branch="main", chunk=1)  # what the last chunk queued
    records.set_status(db, inst, "blocked")  # the real block, as the CLI, the panel and a chargeback make it
    assert _job(db, diary_backfill_id(inst, repo_id, 1))[:2] == ("diary_backfill", "pending")
    diary_jobs.run(db, _as_queued(db, diary_backfill_id(inst, repo_id, 1)), token_for=lambda i: "t", gh=gh)
    assert _backfill(db, inst, repo_id).state == "stopped"
    assert gh.calls == []
    records.set_status(db, inst, "allowed")
    assert diary_jobs.resume_stopped_backfills(db) >= 1
    row = _backfill(db, inst, repo_id)
    assert (row.state, row.cursor) == ("queued", None)
    assert _job(db, diary_backfill_id(inst, repo_id, row.chunks))[:2] == ("diary_backfill", "pending")


def test_a_start_waiting_at_a_block_starts_nothing_and_the_move_back_queues_a_keyed_capped_start(db, gh):
    inst = _BLOCKED_START
    _pending(db, inst)
    records.set_status(db, inst, "allowed")  # the account's own start is queued
    records.set_status(db, inst, "blocked")
    assert _job(db, diary_start_id(inst))[:2] == ("diary_start", "pending")
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    diary_jobs.run(db, _as_queued(db, diary_start_id(inst)), token_for=lambda i: "t", gh=gh)
    assert _backfilled(db, inst) == []
    assert gh.calls == []
    records.set_status(db, inst, "allowed")  # `diary-start:<i>` exists: the move back is a keyed start
    keyed = _jobs(db, f"diary-start:{inst}:%")
    assert [kind for _, kind in keyed] == ["diary_start"]
    assert json.loads(_body(db, keyed[0][0])) == {"installation": {"id": inst}, "repositories": None, "all": False}
    diary_jobs.run(db, _as_queued(db, keyed[0][0]), token_for=lambda i: "t", gh=gh)
    assert len(_backfilled(db, inst)) == diary.BACKFILL_AT_INSTALL  # capped like the first


def test_an_approval_after_a_block_and_a_move_back_to_waiting_queues_its_own_keyed_start(db):
    """An approval starts the diary once, and a second one — no transition — queues nothing. AN APPROVAL OF A `blocked`
    ACCOUNT IS REFUSED (premium panels S4, defect 1: `records.approve` admits only what still waits), so it queues no start
    either. Moved back to `pending`, the account is approved again, and that approval is a move into `allowed` with a
    start already on record: it queues the KEYED start itself (`records.queue_diary_start_on_admission`). The keyed
    start `set_status` queues is the test above's
    (`test_a_start_waiting_at_a_block_starts_nothing_and_the_move_back_queues_a_keyed_capped_start`)."""
    inst = _APPROVED_AGAIN
    _pending(db, inst)
    records.approve(db, inst)
    assert _jobs(db, f"diary-start:{inst}%") == [(f"diary-start:{inst}", "diary_start")]
    records.approve(db, inst)  # already allowed: no transition, nothing queued
    assert _jobs(db, f"diary-start:{inst}%") == [(f"diary-start:{inst}", "diary_start")]
    records.set_status(db, inst, "blocked")
    assert records.approve(db, inst) == 0  # a blocked account is not approved
    assert _jobs(db, f"diary-start:{inst}:%") == []
    records.set_status(db, inst, "pending")  # back to waiting: no move into `allowed`, nothing queued
    assert _jobs(db, f"diary-start:{inst}:%") == []
    assert records.approve(db, inst) == 1  # the control: pending -> allowed moves
    assert [kind for _, kind in _jobs(db, f"diary-start:{inst}:%")] == ["diary_start"]


def test_at_install_the_ten_most_recently_pushed_repositories_are_backfilled(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)] + [_repo(99, pushed_days_ago=None)]
    assert start(db, installation_id=7, repository_ids=None, token="t", gh=gh) == diary.BACKFILL_AT_INSTALL
    assert sorted(_backfilled(db, 7)) == list(range(1, diary.BACKFILL_AT_INSTALL + 1))
    assert _job(db, "diary-backfill:7:1:0")[0] == "diary_backfill"
    since = _backfill(db, 7, 1).since
    assert since.date() == (datetime.now(timezone.utc) - timedelta(days=diary.BACKFILL_DAYS)).date()


def test_a_repository_without_a_push_time_comes_after_every_dated_one(db, gh):
    dated = diary.BACKFILL_AT_INSTALL - 1
    gh.installed = [_repo(99, pushed_days_ago=None)] + [_repo(i, pushed_days_ago=i) for i in range(1, dated + 1)]
    assert start(db, installation_id=7, repository_ids=None, token="t", gh=gh) == diary.BACKFILL_AT_INSTALL
    assert 99 in _backfilled(db, 7)  # the control: nine dated ones left room for exactly one undated
    gh.installed = [_repo(99, pushed_days_ago=None)] + [_repo(i, pushed_days_ago=i) for i in range(1, dated + 2)]
    assert start(db, installation_id=8, repository_ids=None, token="t", gh=gh) == diary.BACKFILL_AT_INSTALL
    assert 99 not in _backfilled(db, 8)


def test_repositories_added_later_are_backfilled_whatever_their_number(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    assert start(db, installation_id=7, repository_ids=list(range(3, 15)), token="t", gh=gh) == 12
    assert sorted(_backfilled(db, 7)) == list(range(3, 15))


def test_a_start_does_not_open_a_repository_that_already_has_a_backfill_and_spends_the_cap_on_new_ones(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    _open(db, 7, 1)
    _open(db, 7, 2)
    assert start(db, installation_id=7, repository_ids=None, token="t", gh=gh) == diary.BACKFILL_AT_INSTALL
    assert sorted(_backfilled(db, 7)) == list(range(1, diary.BACKFILL_AT_INSTALL + 3))
    assert _job(db, "diary-backfill:7:1:0") is None  # the control: the old row got no second chunk-zero job
    assert _job(db, "diary-backfill:7:3:0") is not None


def test_a_start_only_opens_repositories_the_installation_reaches(db, gh):
    gh.installed = [_repo(1, pushed_days_ago=1)]
    assert start(db, installation_id=7, repository_ids=[1, 2], token="t", gh=gh) == 1
    assert _backfilled(db, 7) == [1]


def test_a_keyed_start_whose_repositories_were_unreadable_opens_every_installed_repository(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    _status(db, 7, "allowed")
    # The row the front door's own writer stores for an `added` whose repositories were unreadable.
    assert records.queue_diary_start(db, 7, key="d-1", everything=True)
    diary_jobs.run(db, _as_queued(db, diary_start_id(7, "d-1")), token_for=lambda i: "t", gh=gh)
    assert sorted(_backfilled(db, 7)) == list(range(1, len(gh.installed) + 1))
    # THE OTHER KEYED START, the control: one that does not say `all` (a move back into `allowed`) is capped, so the
    # key is not what lifts the cap.
    _status(db, 8, "allowed")
    assert records.queue_diary_start(db, 8, key="d-3")
    diary_jobs.run(db, _as_queued(db, diary_start_id(8, "d-3")), token_for=lambda i: "t", gh=gh)
    assert len(_backfilled(db, 8)) == diary.BACKFILL_AT_INSTALL


def test_a_start_asked_for_every_repository_and_for_named_ones_is_refused_by_its_writer(db):
    with pytest.raises(ValueError):
        records.queue_diary_start(db, 7, repository_ids=[1], key="d-4", everything=True)
    assert _jobs(db, "diary-start:7:d-4") == []


def test_a_keyed_start_that_names_its_repositories_opens_those_and_no_others(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    _status(db, 7, "allowed")
    assert records.queue_diary_start(db, 7, repository_ids=[13, 14], key="d-2")
    diary_jobs.run(db, _as_queued(db, diary_start_id(7, "d-2")), token_for=lambda i: "t", gh=gh)
    assert sorted(_backfilled(db, 7)) == [13, 14]


def test_the_un_keyed_start_of_an_account_is_capped_through_the_job_too(db, gh):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    _status(db, 7, "allowed")
    assert records.queue_diary_start(db, 7)  # the account's own start, as its writer stores it
    diary_jobs.run(db, _as_queued(db, diary_start_id(7)), token_for=lambda i: "t", gh=gh)
    assert len(_backfilled(db, 7)) == diary.BACKFILL_AT_INSTALL


def test_a_start_says_what_it_opened_and_what_the_cap_left_out(db, gh, capsys):
    gh.installed = [_repo(i, pushed_days_ago=i) for i in range(1, 15)]
    start(db, installation_id=7, repository_ids=None, token="t", gh=gh)
    left_out = len(gh.installed) - diary.BACKFILL_AT_INSTALL
    line = f"diary start installation 7: {diary.BACKFILL_AT_INSTALL} backfills opened, {left_out} left out by the cap"
    assert line in capsys.readouterr().out


def test_a_pending_installation_starts_no_backfill(db, gh, capsys):
    _status(db, 7, "pending")
    gh.installed = [_repo(1, 1)]
    minted = []
    diary_jobs.run(db, _start_job(7), token_for=lambda i: minted.append(i) or "t", gh=gh)
    assert _backfilled(db, 7) == []
    assert minted == []
    assert gh.calls == []
    assert "diary start installation 7: installation is pending, no backfill started" in capsys.readouterr().out


def test_a_pending_installation_still_records_its_live_pushes(db, gh):
    _status(db, 7, "pending")  # a pending installation starts no backfill (above), but its live rows are kept
    gh.assoc = {"c1": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c1"], after="c1"), gh)
    assert _change(db, "c1")["state"] == "pending"


def test_a_start_of_an_installation_that_is_allowed_mints_a_token_and_opens(db, gh):
    _status(db, 7, "allowed")  # the control of the pending test above
    gh.installed = [_repo(1, 1)]
    minted = []
    diary_jobs.run(db, _start_job(7), token_for=lambda i: minted.append(i) or "t", gh=gh)
    assert minted == [7]
    assert _backfilled(db, 7) == [1]


def test_a_blocked_installation_s_chunk_marks_its_backfill_stopped(db, gh):
    _open(db, 7, 501)
    _status(db, 7, "blocked")
    minted = []
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: minted.append(i) or "t", gh=gh)
    assert _backfill(db, 7, 501).state == "stopped"
    assert minted == []
    assert gh.calls == []


def test_a_chunk_called_for_a_blocked_installation_stops_its_backfill_before_any_read(db, gh):
    _open(db, 7, 501)
    _status(db, 7, "blocked")
    out = _chunk(db, 7, 501, gh)
    assert _backfill(db, 7, 501).state == "stopped"
    assert "stopped" in out
    assert gh.calls == []


def test_a_late_chunk_of_a_finished_backfill_moves_nothing(db, gh):
    _open(db, 7, 501, state="done", recorded=12)
    _chunk(db, 7, 501, gh)
    _status(db, 7, "blocked")
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded, row.chunks) == ("done", 12, 0)
    assert gh.calls == []


def test_a_chunk_of_an_installation_that_is_gone_stops_its_backfill(db, gh):
    _open(db, 7, 501)
    db.execute("UPDATE installations SET uninstalled_at = now() WHERE installation_id = 7")
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: pytest.fail("a token was asked for"), gh=gh)
    assert _backfill(db, 7, 501).state == "stopped"


def test_a_chunk_records_at_most_fifty_and_queues_the_next_with_its_cursor(db, gh):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(60, base="dev"), "CUR1"
    out = _chunk(db, 7, 501, gh)
    assert out["recorded"] == diary.BACKFILL_CHUNK
    assert gh.last("merged_pull_requests")["first"] == diary.BACKFILL_CHUNK
    row = _backfill(db, 7, 501)
    assert Cursor.loads(row.cursor) == Cursor("prs", "CUR1")
    assert (row.state, row.recorded, row.chunks) == ("running", diary.BACKFILL_CHUNK, 1)
    assert _job(db, "diary-backfill:7:501:1")[:2] == ("diary_backfill", "pending")
    assert {c["source"] for c in _changes(db, 501)} == {"backfill"}


def test_a_chunk_reads_the_window_and_the_cursor_it_was_left(db, gh):
    _open(db, 7, 501, cursor=Cursor("prs", "CUR0"))
    gh.pulls_page = (), None
    _chunk(db, 7, 501, gh)
    read = gh.last("merged_pull_requests")
    assert read["after"] == "CUR0"
    assert read["since"] == _backfill(db, 7, 501).since


def test_the_next_chunk_is_queued_with_a_body_the_job_can_read_back(db, gh):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), "CUR1"
    _chunk(db, 7, 501, gh)
    gh.pulls_page = (), None
    gh.history = (), None
    queued = db.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = 'diary-backfill:7:501:1'").fetchone()
    queued_job = _delivery(KIND_DIARY_BACKFILL, delivery_id="diary-backfill:7:501:1",
                           event="diary_backfill", body=bytes(queued[0]))
    diary_jobs.run(db, queued_job, token_for=lambda i: "t", gh=gh)
    assert Cursor.loads(_backfill(db, 7, 501).cursor).phase == "commits:diary"


def test_a_next_chunk_that_is_already_queued_is_said_in_the_journal(db, gh, capsys):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), "CUR1"
    assert records.queue_diary_job(db, "diary-backfill:7:501:1", event="diary_backfill", action=None,
                                   kind=KIND_DIARY_BACKFILL, state="done", body=b"{}", installation_id=7)
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert "chunk 1 was already queued" in capsys.readouterr().out


def test_a_requested_backfill_whose_first_chunk_is_already_queued_says_so(db, capsys):
    _status(db, 7, "allowed")
    assert records.queue_diary_job(db, "diary-backfill:7:777:0", event="diary_backfill", action=None,
                                   kind=KIND_DIARY_BACKFILL, state="done", body=b"{}", installation_id=7)
    assert request_backfill(db, installation_id=7, repository_id=777, repo="acme/later", default_branch="main")
    assert "requested, opened, but its first chunk was already queued" in capsys.readouterr().out


def test_the_phases_run_prs_then_both_branches_then_tags(db, gh):
    _open(db, 7, 501)
    for expected in ("commits:diary", "commits:default", "tags", None):
        gh.empty_pages()
        _chunk(db, 7, 501, gh)
        row = _backfill(db, 7, 501)
        assert (Cursor.loads(row.cursor).phase if row.state != "done" else None) == expected
    assert (row.state, row.cursor) == ("done", None)


def test_a_repository_whose_diary_branch_is_its_default_reads_its_history_once(db, gh):
    diary_store.store_branches(db, installation_id=7, repository_id=501, default_branch="main", diary_branch="main",
                               counted=None)
    _open(db, 7, 501)
    seen = []
    for _ in range(3):
        gh.empty_pages()
        _chunk(db, 7, 501, gh)
        row = _backfill(db, 7, 501)
        seen.append(None if row.state == "done" else Cursor.loads(row.cursor).phase)
    assert seen == ["commits:diary", "tags", None]
    assert gh.count("branch_commits") == 1


def test_backfilled_commits_are_final_and_skip_what_a_merged_pull_request_or_a_release_owns(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None))
    write_release(db, installation_id=7, repository_id=501, sha="h3", released_at=_RECENT, pr_number=40,
                  default_branch="main", merged_at=_RECENT)
    rel = P(40, True, "main", "dev")  # the release PR, dev -> main
    gh.history = [_hist("h1", pulls=()), _hist("h2", pulls=(P(12, True, "dev", "feat/a"),)),
                  _hist("h3", pulls=(rel,)), _hist("h4", pulls=(rel,))], None
    _chunk(db, 7, 501, gh)
    assert _change(db, "h1")["state"] == "final"
    assert _change(db, "h4")["state"] == "final"  # h4: direct, then released
    assert _change(db, "h2") is None  # a merged pull request owns it
    assert _change(db, "h3") is None  # h3: main's release squash, via an absorb


def test_a_backfilled_commit_carries_its_own_time_author_and_measured_stats(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None))
    gh.stats = github.CommitStats(5, 2, 3, ("src/widgets/a.py",))
    gh.history = [_hist("s1", pulls=())], None
    _chunk(db, 7, 501, gh)
    row = db.execute("SELECT branch, source, author_login, occurred_at, additions, deletions, files_changed, title "
                     "FROM changes WHERE repository_id = 501 AND sha = 's1'").fetchone()
    assert row == ("dev", "backfill", "ana", _RECENT, 5, 2, 3, "change s1")


def test_backfilled_rebased_release_commits_on_the_default_branch_are_no_change(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:default", None))
    rel = P(47, True, "main", "dev")
    gh.history = [_hist("rb1", pulls=(rel,)), _hist("rb2", pulls=(rel,)), _hist("hf1", pulls=())], None
    _chunk(db, 7, 501, gh)
    assert _change(db, "rb1") is None
    assert _change(db, "rb2") is None
    assert _change(db, "hf1")["state"] == "final"


def test_each_commits_phase_reads_its_own_branch(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None))
    gh.empty_pages()
    _chunk(db, 7, 501, gh)
    assert gh.last("branch_commits")["branch"] == "dev"
    _chunk(db, 7, 501, gh)
    assert gh.last("branch_commits")["branch"] == "main"


def test_the_prs_phase_writes_changes_and_markers_and_counts_only_the_changes(db, gh):
    _open(db, 7, 501)
    gh.pulls_page = (_merged(number=1, base="dev", head="feat/a", sha="m1"),
                     _merged(number=2, base="main", head="dev", sha="r1"),
                     _merged(number=3, base="dev", head="feat/b", sha="m3"),
                     _merged(number=4, base="feat/a", head="feat/c", sha="x4")), None
    _chunk(db, 7, 501, gh)
    assert _change(db, "m1")["kind"] == "pr"
    assert _change(db, "m3")["kind"] == "pr"
    assert _change(db, "r1") is None
    assert _release(db, "r1") == (None, 2)
    assert _change(db, "x4") is None
    assert _backfill(db, 7, 501).recorded == 2


def test_the_prs_line_counts_release_markers_apart_from_the_pull_requests_it_passed_over(db, gh, capsys):
    _open(db, 7, 501)
    gh.pulls_page = (_merged(number=1, base="dev", head="feat/a", sha="m1"),
                     _merged(number=2, base="main", head="dev", sha="r1"),
                     _merged(number=3, base="feat/a", head="feat/c", sha="x3"),
                     _merged(number=4, base="dev", head="feat/d", sha=None)), None
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert "prs, 1 recorded, 1 releases, 2 passed over" in capsys.readouterr().out


def test_backfilled_tags_are_releases_only_on_a_tracked_branch_and_with_a_date(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    gh.on_branch = {"r1": {"main"}}
    gh.tags = [Tag("v1", "r1", _RECENT), Tag("s1-before-rebase", "s1", _RECENT), Tag("v0", "r0", None)], None
    _chunk(db, 7, 501, gh)
    assert (_release(db, "r1"), _release(db, "s1"), _release(db, "r0")) == (("v1", None), None, None)


def test_a_backfilled_tag_is_a_release_on_the_diary_branch_alone_or_on_a_sha_the_diary_knows(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    gh.on_branch = {"d1": {"dev"}}  # `k1` is on no branch the fake knows: only the diary's own row can vouch for it
    gh.tags = [Tag("v2", "d1", _RECENT), Tag("v3", "k1", _RECENT)], None
    known = _merged(number=9, base="dev", head="feat/k", sha="k1")
    diary_jobs.record_merged_pull(db, installation_id=7, repository_id=501, repo="acme/widgets", pull=known,
                                  branches=diary_store.stored_branches(db, 501), token="t", source="backfill", gh=gh)
    _chunk(db, 7, 501, gh)
    assert _release(db, "d1") == ("v2", None)
    assert _release(db, "k1") == ("v3", None)


def test_a_tag_older_than_the_window_is_no_release_and_ends_the_tags_phase(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    gh.on_branch = {"o1": {"main"}}
    old = _backfill(db, 7, 501).since - timedelta(days=1)
    gh.tags = [Tag("old", "o1", old)], "T2"
    _chunk(db, 7, 501, gh)
    assert _release(db, "o1") is None
    assert _backfill(db, 7, 501).state == "done"


def test_a_page_of_tags_inside_the_window_queues_the_next_page(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    gh.tags = [Tag("v1", "r1", _RECENT)], "T2"
    _chunk(db, 7, 501, gh)
    row = _backfill(db, 7, 501)
    assert (row.state, Cursor.loads(row.cursor)) == ("running", Cursor("tags", "T2"))


def test_the_ceiling_stops_the_counting_phases_but_the_tags_are_still_read_and_the_backfill_says_it_was_cut(db, gh):
    _open(db, 7, 501, recorded=diary.BACKFILL_CEILING - 10)
    gh.pulls_page = _pulls(50, base="dev"), "CUR2"
    _chunk(db, 7, 501, gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded) == ("running", diary.BACKFILL_CEILING)
    assert Cursor.loads(row.cursor) == Cursor("tags", None, cut=True)
    assert len(_changes(db, 501)) == 10
    gh.empty_pages()
    gh.on_branch = {"r1": {"main"}}
    gh.tags = [Tag("v1", "r1", _RECENT)], None
    _chunk(db, 7, 501, gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded, _cut(db, 7, 501)) == ("done", diary.BACKFILL_CEILING, True)
    assert _release(db, "r1") == ("v1", None)  # a marker does not count toward the ceiling
    assert gh.count("merged_pull_requests") == 1  # the counting phases were not read again
    assert gh.count("branch_commits") == 0


def test_a_run_that_lands_exactly_on_the_ceiling_with_nothing_left_is_not_cut(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:default", None), recorded=diary.BACKFILL_CEILING - 2)
    gh.history = [_hist("e1", pulls=()), _hist("e2", pulls=())], None
    _chunk(db, 7, 501, gh)
    assert Cursor.loads(_backfill(db, 7, 501).cursor) == Cursor("tags", None, cut=False)
    gh.empty_pages()
    _chunk(db, 7, 501, gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded, _cut(db, 7, 501)) == ("done", diary.BACKFILL_CEILING, False)
    assert len(_changes(db, 501)) == 2  # the control: the ceiling really was reached


def test_the_ceiling_bounds_a_page_of_commits_too(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None), recorded=diary.BACKFILL_CEILING - 3)
    gh.history = [_hist(f"q{i}", pulls=()) for i in range(5)], "H2"
    _chunk(db, 7, 501, gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded) == ("running", diary.BACKFILL_CEILING)
    assert Cursor.loads(row.cursor) == Cursor("tags", None, cut=True)
    assert len(_changes(db, 501)) == 3


def test_the_ceiling_inside_the_last_page_of_the_last_counting_phase_is_cut_when_commits_were_left_out(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:default", None), recorded=diary.BACKFILL_CEILING - 2)
    gh.history = [_hist(f"u{i}", pulls=()) for i in range(3)], None  # no further page, but one commit has no room
    _chunk(db, 7, 501, gh)
    assert Cursor.loads(_backfill(db, 7, 501).cursor) == Cursor("tags", None, cut=True)
    assert len(_changes(db, 501)) == 2


def test_the_ceiling_at_the_end_of_the_pull_requests_is_cut_because_the_commit_phases_are_skipped(db, gh):
    _open(db, 7, 501, recorded=diary.BACKFILL_CEILING - 2)
    gh.pulls_page = _pulls(2, base="dev"), None  # all consumed, no further page: only the commit phases are left
    _chunk(db, 7, 501, gh)
    assert Cursor.loads(_backfill(db, 7, 501).cursor) == Cursor("tags", None, cut=True)


def test_a_backfill_that_ends_before_the_ceiling_is_not_marked_cut(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    gh.empty_pages()
    _chunk(db, 7, 501, gh)
    assert (_backfill(db, 7, 501).state, _cut(db, 7, 501)) == ("done", False)


def test_the_window_is_ninety_days(db):
    _status(db, 7, "allowed")
    request_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="main")
    assert _backfill(db, 7, 501).since.date() == (datetime.now(timezone.utc) - timedelta(days=90)).date()


def test_a_chunk_that_fails_its_last_attempt_marks_the_backfill_failed(db, gh):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.GitHubError("boom", status=502))
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _error(db, 7, 501)) == ("failed", "GitHubError")


def test_a_stopped_run_that_was_cut_keeps_its_cut(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None, cut=True), recorded=diary.BACKFILL_CEILING)
    _status(db, 7, "blocked")
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _cut(db, 7, 501)) == ("stopped", True)


def test_a_stopped_run_that_was_not_cut_is_not_marked_cut(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None))
    _status(db, 7, "blocked")
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _cut(db, 7, 501)) == ("stopped", False)


def test_a_failed_run_that_was_cut_keeps_its_cut(db, gh):
    _open(db, 7, 501, cursor=Cursor("tags", None, cut=True), recorded=diary.BACKFILL_CEILING)
    gh.raise_on("repository_tags", github.GitHubError("boom", status=502))
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _cut(db, 7, 501)) == ("failed", True)


@pytest.mark.parametrize("read", ["merged_pull_requests", "branch_commits", "repository_tags"])
def test_a_repository_github_no_longer_shows_stops_its_backfill_once_and_says_why(db, gh, capsys, read):
    """Removed from the App, deleted or transferred: every read answers 404, and five attempts would end the backfill
    `failed` by `GitHubError`, which is the rate spec §9 reads as GitHub breaking. It stops at once instead, with its
    reason in the row, and the job ends without raising, so nothing retries it."""
    cursor = {"merged_pull_requests": None, "branch_commits": Cursor("commits:diary", None),
              "repository_tags": Cursor("tags", None)}[read]
    _open(db, 7, 501, cursor=cursor, recorded=3)
    gh.raise_on(read, github.GitHubError("POST /graphql answered with errors (NOT_FOUND)", status=404))
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    row = _backfill(db, 7, 501)
    assert (row.state, row.recorded, _error(db, 7, 501)) == ("stopped", 3, "repository not reachable")
    assert gh.count(read) == 1  # the control: the read was made, and it was the 404 that stopped it
    assert _jobs(db, "diary-backfill:7:501:%") == []
    assert "diary backfill acme/widgets: stopped, repository not reachable (GitHub answered 404)" in capsys.readouterr().out


def test_a_first_chunk_whose_repository_is_gone_before_any_branches_were_stored_stops_too(db, gh):
    _open(db, 7, 501)
    db.execute("DELETE FROM diary_branches WHERE repository_id = 501")
    gh.raise_on("merged_pull_bases", github.GitHubError("POST /graphql answered with errors (NOT_FOUND)", status=404))
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _error(db, 7, 501)) == ("stopped", "repository not reachable")


def test_a_failure_that_is_not_a_404_still_spends_an_attempt(db, gh):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.GitHubError("boom", status=500))
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _error(db, 7, 501)) == ("queued", None)


def test_a_backfill_stopped_because_its_repository_is_gone_is_not_resumed_every_hour(db):
    _open(db, 7, 501, state="stopped", cursor=Cursor("commits:default", "H1"), recorded=30)
    db.execute("UPDATE diary_backfills SET error = 'repository not reachable' WHERE installation_id = 7 "
               "AND repository_id = 501")
    _open(db, 8, 502, state="stopped", cursor=Cursor("commits:default", "H1"), recorded=30)  # the control: a block's
    diary_jobs.resume_stopped_backfills(db)
    assert (_backfill(db, 7, 501).state, _backfill(db, 8, 502).state) == ("stopped", "queued")
    assert _jobs(db, "diary-backfill:7:501:%") == []


def test_a_chunk_that_fails_an_earlier_attempt_leaves_the_backfill_to_retry(db, gh):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.GitHubError("boom", status=502))
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS - 1), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _error(db, 7, 501)) == ("queued", None)


def test_a_rate_limit_on_the_last_attempt_is_a_wait_and_not_a_failure(db, gh):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.RateLimited("slow down", status=403, retry_after_s=30))
    with pytest.raises(queue.Later):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert _backfill(db, 7, 501).state == "queued"


def test_a_failure_is_recorded_by_its_class_and_never_its_message(db, gh):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.GitHubError("postgresql://u:secret@h/db", status=502))
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert _error(db, 7, 501) == "GitHubError"  # the control: the failure was marked, by its class
    assert "secret" not in _error(db, 7, 501)


def test_a_failure_in_an_aborted_transaction_is_re_raised_with_a_journal_line_and_not_masked(db, gh, capsys):
    _open(db, 7, 501)

    def break_the_transaction(*args, **kwargs):
        with pytest.raises(psycopg.errors.UndefinedTable):
            db.execute("SELECT * FROM a_table_that_is_not_there")
        raise github.GitHubError("boom", status=502)

    gh.merged_pull_requests = break_the_transaction
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert "could not be marked failed" in capsys.readouterr().out
    db.rollback()


def test_a_database_error_while_marking_the_failure_does_not_replace_the_original_exception(db, gh, monkeypatch, capsys):
    _open(db, 7, 501)
    gh.raise_on("merged_pull_requests", github.GitHubError("boom", status=502))

    def broken_marking(*args, **kwargs):
        db.execute("SELECT * FROM a_table_that_is_not_there")

    monkeypatch.setattr(diary_store, "finish_backfill", broken_marking)
    with pytest.raises(github.GitHubError):  # not UndefinedTable
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert "the failed marking could not be written: UndefinedTable" in capsys.readouterr().out
    assert db.execute("SELECT 1").fetchone() == (1,)  # the savepoint left the transaction usable
    assert _backfill(db, 7, 501).state == "queued"


# --- a reserve of the installation's GitHub budget is kept for reviews --------------------------------------------


def _budget(remaining: int, *, reset_in: int = 600) -> github.Budget:
    """The real answer's budget (`diary_fakes.BUDGET`) with `remaining` left and its reset `reset_in` seconds away."""
    return replace(BUDGET, remaining=remaining, reset=int(time.time()) + reset_in)


#: The least the reserve lets a backfill start a read with, and one under it.
_AT_RESERVE = math.ceil(BUDGET.limit * diary.DIARY_BUDGET_RESERVE)
_UNDER_RESERVE = _AT_RESERVE - 1


def test_a_chunk_under_the_reserve_waits_for_the_reset_and_writes_nothing(db, gh):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), None
    gh.budget = _budget(_UNDER_RESERVE)
    with pytest.raises(queue.Later) as e:
        diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert 590 <= e.value.outcome.wait_s <= 600
    assert e.value.outcome.error == f"GitHub budget kept for reviews: {_UNDER_RESERVE}/{BUDGET.limit}"
    assert gh.calls == ["core_budget"]  # asked before any other read
    row = _backfill(db, 7, 501)
    assert (row.state, row.chunks, row.recorded, row.cursor) == ("queued", 0, 0, None)
    assert (_changes(db, 501), _jobs(db, "diary-backfill:7:501:%")) == ([], [])


def test_a_chunk_at_the_reserve_reads_on(db, gh):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), None
    gh.budget = _budget(_AT_RESERVE)
    assert _chunk(db, 7, 501, gh)["recorded"] == 3


def test_an_unreadable_budget_is_read_on_and_the_chunk_says_so(db, gh, capsys):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), None
    gh.raise_on("core_budget", github.GitHubError("GET /rate_limit failed (500)", status=500))
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert _backfill(db, 7, 501).recorded == 3
    out = capsys.readouterr().out
    assert "prs, 3 recorded" in out and "GitHub budget unreadable (GitHubError), read on" in out


def test_a_budget_read_the_wire_dropped_is_read_on_too(db, gh, capsys):
    """`github.request` turns a refused connection into `GitHubError`, but a read that times out mid-answer raises
    `TimeoutError` (an `OSError`) straight through it."""
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), None
    gh.raise_on("core_budget", TimeoutError("The read operation timed out"))
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert _backfill(db, 7, 501).recorded == 3
    assert "GitHub budget unreadable (TimeoutError), read on" in capsys.readouterr().out


def test_a_rate_limit_on_the_budget_read_itself_is_a_wait(db, gh):
    _open(db, 7, 501)
    gh.raise_on("core_budget", github.RateLimited("GET /rate_limit refused for rate reasons (429)", status=429,
                                                  retry_after_s=45))
    with pytest.raises(queue.Later) as e:
        diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert e.value.outcome.wait_s == 45
    assert gh.calls == ["core_budget"]


def test_a_readable_budget_is_not_said_in_the_journal(db, gh, capsys):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(3, base="dev"), None
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    out = capsys.readouterr().out
    assert "prs, 3 recorded" in out and "budget" not in out  # the control: the line itself was written


def test_the_commits_phase_asks_again_before_its_commit_reads(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None))
    gh.history = [_hist("b1", pulls=()), _hist("b2", pulls=())], None
    gh.budget = [_budget(_AT_RESERVE), _budget(_UNDER_RESERVE)]
    with pytest.raises(queue.Later):
        _chunk(db, 7, 501, gh)
    assert (gh.count("core_budget"), gh.count("branch_commits"), gh.count("commit_stats")) == (2, 1, 0)
    assert _changes(db, 501) == []
    assert Cursor.loads(_backfill(db, 7, 501).cursor) == Cursor("commits:diary", None)


def test_a_commits_page_with_nothing_to_read_does_not_ask_again(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", None))
    gh.history = [_hist("b3", pulls=(P(12, True, "dev", "feat/a"),))], None  # owned by a merged pull request
    _chunk(db, 7, 501, gh)
    assert (gh.count("core_budget"), gh.count("commit_stats")) == (1, 0)
    assert Cursor.loads(_backfill(db, 7, 501).cursor).phase == "commits:default"  # the control: the chunk ran


def test_a_budget_wait_on_the_last_attempt_is_not_a_failure(db, gh):
    _open(db, 7, 501)
    gh.budget = _budget(_UNDER_RESERVE)
    with pytest.raises(queue.Later):
        diary_jobs.run(db, _chunk_job(7, 501, attempts=queue.MAX_ATTEMPTS), token_for=lambda i: "t", gh=gh)
    assert (_backfill(db, 7, 501).state, _error(db, 7, 501)) == ("queued", None)


def test_a_live_push_is_not_held_for_the_budget(db, gh):
    gh.budget = _budget(0)
    gh.assoc = {"lp1": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["lp1"], after="lp1"), gh)
    assert _change(db, "lp1")["state"] == "pending"
    assert gh.count("core_budget") == 0


def test_the_console_can_ask_for_a_repository_left_out_at_install(db):
    _status(db, 7, "allowed")
    assert request_backfill(db, installation_id=7, repository_id=777, repo="acme/later", default_branch="main")
    assert not request_backfill(db, installation_id=7, repository_id=777, repo="acme/later", default_branch="main")
    assert _jobs(db, "diary-backfill:7:777:%") == [("diary-backfill:7:777:0", "diary_backfill")]


def test_the_console_cannot_ask_for_a_backfill_of_an_installation_that_is_not_allowed(db):
    _status(db, 7, "pending")
    assert not request_backfill(db, installation_id=7, repository_id=777, repo="acme/later", default_branch="main")
    assert _backfilled(db, 7) == []
    _status(db, 7, "allowed")  # the control: the same call is a yes once the installation is
    assert request_backfill(db, installation_id=7, repository_id=777, repo="acme/later", default_branch="main")


def test_a_flip_of_the_diary_branch_backfills_again(db, gh):
    _open(db, 7, 501, state="done")

    def derive():
        ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="main",
                        token="t", gh=gh)

    gh.pulls_by_base = {"dev": 239, "main": 69}
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    derive()  # re-derived, still `dev`: no flip
    assert _jobs(db, "diary-backfill:7:501:%") == []
    assert diary_store.stored_branches(db, 501).diary == "dev"
    gh.pulls_by_base = {"dev": 10, "main": 300}
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    derive()  # `main` leads: a candidate, not yet a flip
    assert _jobs(db, "diary-backfill:7:501:%") == []
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    derive()  # `main` again: a flip
    row = _backfill(db, 7, 501)
    assert (row.state, row.cursor, row.recorded) == ("queued", None, 0)
    assert row.since.date() == (datetime.now(timezone.utc) - timedelta(days=diary.BACKFILL_DAYS)).date()
    assert _jobs(db, "diary-backfill:7:501:%") == [(f"diary-backfill:7:501:{row.chunks}", "diary_backfill")]


def test_a_flip_while_a_backfill_runs_rewinds_it_to_the_first_phase_and_queues_nothing(db, gh):
    _open(db, 7, 501, state="running", cursor=Cursor("commits:default", "CUR9"), recorded=40)
    _derive(db, gh, _MAIN_LEADS)  # the candidate
    assert _backfill(db, 7, 501).recorded == 40  # the control: one derivation rewinds nothing
    _derive(db, gh, _MAIN_LEADS)  # the flip
    row = _backfill(db, 7, 501)
    assert (row.state, row.cursor, row.recorded) == ("running", None, 0)
    assert _jobs(db, "diary-backfill:7:501:%") == []


def test_a_chunk_that_finds_a_flip_works_from_the_rewound_row(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:default", "CUR9"), recorded=40)
    _derive(db, gh, _MAIN_LEADS)  # the candidate: the chunk's own derivation is the second, and flips
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    gh.pulls_page = None
    out = _chunk(db, 7, 501, gh)
    assert out["phase"] == "prs"
    assert gh.count("branch_commits") == 0


def test_a_chunk_works_with_the_stored_default_branch_and_not_the_one_frozen_in_its_body(db, gh):
    _open(db, 7, 501, cursor=Cursor("commits:diary", "H1"))
    diary_store.store_branches(db, installation_id=7, repository_id=501, default_branch="trunk", diary_branch="dev",
                               counted=None)
    gh.empty_pages()
    _chunk(db, 7, 501, gh)  # its body says `main`
    assert gh.count("merged_pull_bases") == 0  # nothing re-derived
    assert diary_store.stored_branches(db, 501).default == "trunk"
    assert Cursor.loads(_backfill(db, 7, 501).cursor).phase == "commits:default"  # not rewound
    _chunk(db, 7, 501, gh)
    assert gh.last("branch_commits")["branch"] == "trunk"
    job = db.execute("SELECT body FROM webhook_deliveries WHERE delivery_id = 'diary-backfill:7:501:2'").fetchone()
    assert json.loads(bytes(job[0]))["repository"]["default_branch"] == "trunk"


def test_a_chunk_derives_the_branches_before_it_locks_its_backfill_row(db, gh, monkeypatch):
    _open(db, 7, 501)
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    gh.empty_pages()
    order = []
    store_branches, backfill_of = diary_store.store_branches, diary_store.backfill_of
    monkeypatch.setattr(diary_store, "store_branches", lambda *a, **k: order.append("branches") or store_branches(*a, **k))
    monkeypatch.setattr(diary_store, "backfill_of", lambda *a, **k: order.append("row") or backfill_of(*a, **k))
    _chunk(db, 7, 501, gh)
    assert order[:2] == ["branches", "row"]  # the live jobs' order: a flip upserts the branches, then locks the row


def test_a_late_chunk_of_a_finished_backfill_costs_no_derivation_even_when_the_branches_are_stale(db, gh):
    _open(db, 7, 501, state="done")
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    _chunk(db, 7, 501, gh)
    assert gh.calls == []
    assert _jobs(db, "diary-backfill:7:501:%") == []


def test_a_chunk_that_waited_on_a_flip_works_with_the_branches_the_flip_stored(db, gh, monkeypatch):
    diary_store.store_branches(db, installation_id=7, repository_id=501, default_branch="master",
                               diary_branch="master", counted=None)
    _open(db, 7, 501, cursor=Cursor("commits:default", "CUR9"), recorded=5)
    gh.pulls_page = (_merged(number=1, base="main", head="feat/a", sha="m1"),), None
    backfill_of = diary_store.backfill_of
    waited = []

    def after_a_concurrent_flip(*args, **kwargs):
        if not waited:  # what a live job's committed flip did while this chunk waited for the row lock
            waited.append(True)
            diary_store.store_branches(db, installation_id=7, repository_id=501, default_branch="main",
                                      diary_branch="main", counted=None)
            diary_store.reopen_backfill(db, 7, 501, since=_backfill(db, 7, 501).since)
        return backfill_of(*args, **kwargs)

    monkeypatch.setattr(diary_store, "backfill_of", after_a_concurrent_flip)
    _chunk(db, 7, 501, gh)
    assert waited  # the control: the flip happened between the derivation and the lock
    assert _change(db, "m1")["kind"] == "pr"  # a `main`-based pull request is a change under the new pair, not `ignore`
    assert diary_store.stored_branches(db, 501).diary == "main"


def test_a_flip_on_a_repository_with_no_backfill_says_so_and_opens_nothing(db, gh, capsys):
    _seed(db, 7, 501)
    _derive(db, gh, _MAIN_LEADS)
    _derive(db, gh, _MAIN_LEADS)
    assert diary_store.stored_branches(db, 501).diary == "main"  # the control: it flipped
    assert "diary branch moved from dev to main, no backfill to rewind" in capsys.readouterr().out
    assert _backfilled(db, 7) == []
    assert _jobs(db, "diary-backfill:%") == []


def test_a_flip_whose_chunk_is_already_queued_says_so(db, gh, capsys):
    _open(db, 7, 501, state="done")
    assert records.queue_diary_job(db, "diary-backfill:7:501:1", event="diary_backfill", action=None,
                                   kind=KIND_DIARY_BACKFILL, state="done", body=b"{}", installation_id=7)
    _derive(db, gh, _MAIN_LEADS)
    _derive(db, gh, _MAIN_LEADS)
    assert "backfill rewound, but chunk 1 was already queued" in capsys.readouterr().out


def test_a_first_derivation_is_no_flip(db, gh):
    _open(db, 7, 501, state="done")
    db.execute("DELETE FROM diary_branches WHERE repository_id = 501")
    gh.pulls_by_base = {"main": 5}
    ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="main", token="t",
                    gh=gh)
    assert diary_store.stored_branches(db, 501).diary == "main"  # the control: it was derived
    assert _jobs(db, "diary-backfill:7:501:%") == []
    assert _backfill(db, 7, 501).state == "done"


# --- a flip rewrites the roles, and needs two derivations to agree ------------------------------------------------

_MAIN_LEADS = {"dev": 10, "main": 300}
_DEV_LEADS = {"dev": 300, "main": 10}
_TRUNK_LEADS = {"dev": 10, "main": 10, "trunk": 300}


def _record(db, gh, pull, *, diary_branch, default="main"):
    """`record_merged_pull` as the rewound backfill runs it, under the pair `diary_branch`/`default`."""
    return diary_jobs.record_merged_pull(
        db, installation_id=7, repository_id=501, repo="acme/widgets", pull=pull, token="t", source="backfill", gh=gh,
        branches=diary_store.Branches(default=default, diary=diary_branch, derived_at=_RECENT))


def _derive(db, gh, counts):
    """One derivation, a day after the last, with `counts` merged pull requests per base."""
    gh.pulls_by_base = counts
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    return ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="main",
                           token="t", gh=gh)


def test_a_change_a_flip_makes_a_release_leaves_one_marker_and_no_change(db, gh):
    _seed(db)
    absorb = _merged(number=21, base="dev", head="main", sha="a21")  # main into dev: a change while dev is the diary
    other = _merged(number=27, base="dev", head="feat/o", sha="o27")
    assert _record(db, gh, absorb, diary_branch="dev") == "change"
    assert _record(db, gh, other, diary_branch="dev") == "change"
    assert _change(db, "a21")["kind"] == "pr"  # the control: the old role wrote its row
    assert _record(db, gh, absorb, diary_branch="main") == "release"
    assert _release(db, "a21") == (None, 21)
    assert _change(db, "a21") is None
    assert _change(db, "o27")["pr_number"] == 27  # the control: only that pull request's row went
    # A release fast-forwarded to another pull request's merge commit shares its sha: that change is not the release's.
    assert _record(db, gh, _merged(number=41, base="main", head="dev", sha="o27"), diary_branch="dev") == "release"
    assert (_change(db, "o27")["pr_number"], _release(db, "o27")) == (27, (None, 41))


def test_a_release_a_flip_makes_a_change_leaves_one_change_and_a_tag_keeps_its_own_marker(db, gh):
    _seed(db)
    release = _merged(number=22, base="main", head="dev", sha="r22")
    tagged = _merged(number=23, base="main", head="dev", sha="r23")
    others = (_merged(number=28, base="main", head="dev", sha="r28"), _merged(number=29, base="main", head="dev", sha="r29"))
    for pull in (release, tagged, *others):
        assert _record(db, gh, pull, diary_branch="dev") == "release"
    for sha, tag in (("r23", "v23"), ("r29", "v29")):
        write_release(db, installation_id=7, repository_id=501, sha=sha, released_at=_RECENT, tag=tag)
    assert (_release(db, "r22"), _release(db, "r23")) == ((None, 22), ("v23", 23))  # the control: both were markers
    for pull in (release, tagged):
        assert _record(db, gh, pull, diary_branch="main") == "change"
    assert (_change(db, "r22")["kind"], _change(db, "r23")["kind"]) == ("pr", "pr")
    assert _release(db, "r22") is None
    assert _release(db, "r23") == ("v23", None)  # the tag is a release of its own; the pull request's half is gone
    assert db.execute("SELECT merged_at FROM releases WHERE repository_id = 501 AND sha = 'r23'").fetchone() == (None,)
    assert (_release(db, "r28"), _release(db, "r29")) == ((None, 28), ("v29", 29))  # the control: theirs stay


def test_a_pull_request_a_flip_leaves_untracked_keeps_neither_its_change_nor_its_marker(db, gh):
    _seed(db)
    feature = _merged(number=24, base="dev", head="feat/x", sha="f24")
    release = _merged(number=25, base="main", head="dev", sha="r25")
    kept = _merged(number=26, base="trunk", head="feat/k", sha="k26")
    assert [_record(db, gh, p, diary_branch="dev") for p in (feature, release)] == ["change", "release"]
    assert _record(db, gh, kept, diary_branch="trunk", default="trunk") == "change"
    assert (_change(db, "f24")["pr_number"], _release(db, "r25")) == (24, (None, 25))  # the control
    for pull in (feature, release):
        assert _record(db, gh, pull, diary_branch="trunk", default="trunk") == "ignore"
    assert (_change(db, "f24"), _release(db, "r25")) == (None, None)
    assert _change(db, "k26")["pr_number"] == 26  # the control: a tracked pull request's row stays


def test_one_derivation_with_a_new_winner_does_not_flip_and_the_next_that_agrees_does(db, gh, capsys):
    _open(db, 7, 501, state="done")
    assert _derive(db, gh, _MAIN_LEADS).diary == "dev"
    assert diary_store.stored_branches(db, 501).candidate == "main"
    assert (_backfill(db, 7, 501).state, _jobs(db, "diary-backfill:7:501:%")) == ("done", [])
    assert "diary branches acme/widgets: main leads dev, kept until the next derivation agrees" in capsys.readouterr().out
    assert _derive(db, gh, _MAIN_LEADS).diary == "main"
    assert diary_store.stored_branches(db, 501).candidate is None
    row = _backfill(db, 7, 501)
    assert row.state == "queued"
    assert _jobs(db, "diary-backfill:7:501:%") == [(f"diary-backfill:7:501:{row.chunks}", "diary_backfill")]


def test_a_winner_that_does_not_lead_twice_in_a_row_never_flips(db, gh):
    _open(db, 7, 501, state="done")
    # main, then the stored dev (clears it), main again, trunk (replaces it), main again: never twice in a row.
    for counts in (_MAIN_LEADS, _DEV_LEADS, _MAIN_LEADS, _TRUNK_LEADS, _MAIN_LEADS):
        assert _derive(db, gh, counts).diary == "dev"
    assert diary_store.stored_branches(db, 501).candidate == "main"  # the control: the last one did name a candidate
    assert (_backfill(db, 7, 501).state, _jobs(db, "diary-backfill:7:501:%")) == ("done", [])


def test_a_derivation_that_names_the_stored_branch_clears_the_candidate(db, gh):
    _open(db, 7, 501, state="done")
    _derive(db, gh, _MAIN_LEADS)
    assert diary_store.stored_branches(db, 501).candidate == "main"  # the control: there was one to clear
    _derive(db, gh, _DEV_LEADS)
    assert diary_store.stored_branches(db, 501).candidate is None


def test_a_chunk_says_what_it_did(db, gh, capsys):
    _open(db, 7, 501)
    gh.pulls_page = _pulls(60, base="dev"), "CUR1"
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    line = (f"diary backfill acme/widgets: prs, {diary.BACKFILL_CHUNK} recorded, 0 releases, 0 passed over, "
            f"{diary.BACKFILL_CHUNK} so far, chunk 1 queued")
    assert line in capsys.readouterr().out


def test_the_ceiling_is_said_in_the_journal(db, gh, capsys):
    _open(db, 7, 501, recorded=diary.BACKFILL_CEILING - 1)
    gh.pulls_page = _pulls(5, base="dev"), "CUR2"
    diary_jobs.run(db, _chunk_job(7, 501), token_for=lambda i: "t", gh=gh)
    assert f"ceiling of {diary.BACKFILL_CEILING} reached, older changes not recorded" in capsys.readouterr().out


def _stopped_by_a_block(db, installation_id: int, repository_id: int) -> None:
    """A backfill a block stopped, the way a chunk leaves it: a cursor kept, the installation blocked then allowed."""
    _open(db, installation_id, repository_id, state="stopped", cursor=Cursor("commits:default", "H1"), recorded=30)


def test_a_stopped_backfill_of_an_allowed_installation_is_resumed_once(db):
    _stopped_by_a_block(db, 7, 501)
    assert diary_jobs.resume_stopped_backfills(db) >= 1
    row = _backfill(db, 7, 501)
    assert (row.state, row.cursor, row.recorded, row.chunks) == ("queued", None, 0, 1)
    assert row.since.date() == (datetime.now(timezone.utc) - timedelta(days=diary.BACKFILL_DAYS)).date()
    assert _jobs(db, "diary-backfill:7:501:%") == [("diary-backfill:7:501:1", "diary_backfill")]
    body = json.loads(bytes(db.execute(
        "SELECT body FROM webhook_deliveries WHERE delivery_id = 'diary-backfill:7:501:1'").fetchone()[0]))
    assert body["repository"] == {"id": 501, "full_name": "acme/widgets", "default_branch": "main"}
    assert diary_jobs.resume_stopped_backfills(db) == 0  # the row is `queued` now
    assert _jobs(db, "diary-backfill:7:501:%") == [("diary-backfill:7:501:1", "diary_backfill")]


def test_a_stopped_backfill_is_resumed_only_where_the_diary_works_for_the_installation(db):
    _stopped_by_a_block(db, 7, 501)  # the control: this one is resumed
    _stopped_by_a_block(db, 8, 502)
    _status(db, 8, "blocked")
    _stopped_by_a_block(db, 9, 503)
    _status(db, 9, "pending")
    _stopped_by_a_block(db, 10, 504)
    _uninstalled(db, 10)
    _open(db, 11, 505, state="failed")  # a failed run spent its attempts and is not retried
    diary_jobs.resume_stopped_backfills(db)
    assert _backfill(db, 7, 501).state == "queued"
    assert [_backfill(db, i, r).state for i, r in ((8, 502), (9, 503), (10, 504), (11, 505))] == [
        "stopped", "stopped", "stopped", "failed"]
    assert [_jobs(db, f"diary-backfill:{i}:%") for i in (8, 9, 10, 11)] == [[], [], [], []]


def test_a_stopped_backfill_that_has_no_stored_branches_is_resumed_with_the_default_its_last_chunk_named(db):
    _stopped_by_a_block(db, 7, 501)
    db.execute("DELETE FROM diary_branches WHERE repository_id = 501")
    diary_jobs._queue_chunk(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="trunk",
                            chunk=0)
    assert diary_jobs.resume_stopped_backfills(db) >= 1
    assert _backfill(db, 7, 501).state == "queued"
    body = json.loads(bytes(db.execute(
        "SELECT body FROM webhook_deliveries WHERE delivery_id = 'diary-backfill:7:501:1'").fetchone()[0]))
    assert body["repository"]["default_branch"] == "trunk"


def test_a_stopped_backfill_with_no_default_branch_to_resume_with_stays_stopped_and_says_so(db, capsys):
    _stopped_by_a_block(db, 7, 501)
    _stopped_by_a_block(db, 8, 502)  # the control: it has its branches and is resumed
    db.execute("DELETE FROM diary_branches WHERE repository_id = 501")
    diary_jobs.resume_stopped_backfills(db)
    assert _backfill(db, 7, 501).state == "stopped"
    assert _backfill(db, 8, 502).state == "queued"
    out = capsys.readouterr().out
    assert "diary backfill acme/widgets: stopped, and no default branch is known to resume it with" in out


def test_a_backfill_that_stopped_being_stopped_since_the_list_was_read_is_not_counted_as_resumed(db, monkeypatch):
    """The list is read, then each row is rewound under its own lock; a chain that ran meanwhile has the row `running`,
    and `reopen_backfill` answers `None` for it. That is a resume that did not happen and must not be counted."""
    _open(db, 7, 501, state="running", cursor=Cursor("commits:default", "H1"), recorded=30)
    _stopped_by_a_block(db, 8, 502)
    stale = [(7, 501, "acme/widgets", 0), (8, 502, "acme/widgets", 0)]
    monkeypatch.setattr(diary_store, "stopped_backfills", lambda conn: stale)
    assert diary_jobs.resume_stopped_backfills(db) == 1
    assert (_backfill(db, 7, 501).state, _backfill(db, 8, 502).state) == ("running", "queued")
    assert _jobs(db, "diary-backfill:7:501:%") == []
