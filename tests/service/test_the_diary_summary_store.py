"""The summary ledger and its store, against a real Postgres (P2 plan, Task 5).

Every row a test reads is read by `(repository_id, sha)` or by an installation id the test made, never by a whole-table
count: the ledger is shared with whatever else the suite committed, and a count over it says nothing about this test's rows.
The delivery queue the catch-up must not re-offer is the real `webhook_deliveries`, written by `records.queue_diary_job`.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service import diary, records  # noqa: E402 - after the importorskip, on purpose
from diffox.service.diary_store import (  # noqa: E402
    Change,
    backfill_calls,
    calls_of,
    drop_pending,
    fold_pending,
    forget_pull_change,
    installation_awaiting_summaries,
    recorded_costs,
    record_call,
    summary_target,
    unsummarised,
    write_change,
    write_release,
    write_summary,
)
from diffox.service.diary_summary import settled  # noqa: E402
from diffox.service.identity import diary_summary_id  # noqa: E402

_T = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
# Installation and repository ids this file alone uses, so its rows are its own.
_I, _R = 9501, 951


def _change(**over) -> Change:
    base = Change(
        installation_id=_I, repository_id=_R, repo="acme/widgets", sha="a0", branch="dev", kind="commit",
        state="final", source="live", pr_number=None, pending_pr=None, title="a title", author_login="ada",
        author_name="Ada", author_is_bot=False, merged_by_login=None, occurred_at=_T, utc_offset=60,
        files_changed=3, additions=10, deletions=2, paths=("src/a.py",), change_kind=None, review_id=None,
    )
    return replace(base, **over)


def _target(db, sha="a0", repository_id=_R, kind="commit", **over):
    """Write a change and read it back as the job does."""
    assert write_change(db, _change(sha=sha, repository_id=repository_id, kind=kind, **over))
    target = summary_target(db, repository_id, sha, kind)
    assert target is not None
    return target


def _rows(db, repository_id, sha):
    return db.execute(
        "SELECT attempt, outcome, reason, input_tokens, cost_usd FROM summary_calls "
        "WHERE repository_id = %s AND sha = %s ORDER BY attempt", (repository_id, sha)).fetchall()


def _installation(db, installation_id, status, uninstalled_days_ago=None):
    db.execute(
        "INSERT INTO installations (installation_id, account_login, status, uninstalled_at) "
        "VALUES (%s, %s, %s, CASE WHEN %s::int IS NULL THEN NULL ELSE now() - make_interval(days => %s::int) END)",
        (installation_id, f"acct{installation_id}", status, uninstalled_days_ago, uninstalled_days_ago))
    if status == "allowed":
        _key(db, installation_id)


def _key(db, installation_id):
    """The account's own Anthropic key (the row the key card leaves), without which its summaries wait (`records.held_back`)."""
    db.execute("INSERT INTO provider_keys (installation_id, provider, sealed, tail) VALUES (%s, 'anthropic', "
               "'v1.sealed.for-this-test', 'Q7xa')", (installation_id,))


def _queue(db, installation_id, repository_id, sha, row_kind, state):
    """One summary delivery in the real queue table, written by the real writer. Its kind is a plain word: the job that
    writes these is Task 6's, and the table puts no constraint on it (`states` names the others)."""
    return records.queue_diary_job(db, diary_summary_id(installation_id, repository_id, sha, row_kind),
                                   event="diary_summary", action=None, kind="diary_summary", state=state, body=b"{}",
                                   installation_id=installation_id)


def _sent(**over):
    return dict(model=diary.SUMMARY_MODEL, lang="en", input_tokens=900, output_tokens=40, cost_usd=Decimal("0.001"),
                stop_reason="end_turn", seconds=1.5, **over)


# --- the ledger --------------------------------------------------------------------------------------------------


def test_the_costs_of_a_change_are_its_model_calls_only_and_a_missing_one_stays_missing(db):
    t = _target(db)
    assert recorded_costs(db, t) == []
    record_call(db, t, attempt=-1, outcome="error", reason="github_404")   # no call
    record_call(db, t, attempt=0, outcome="skipped", reason="no_files")    # no call
    record_call(db, t, attempt=1, outcome="invalid", reason="words", **_sent())
    record_call(db, t, attempt=2, outcome="invalid", reason="APIConnectionError", model=diary.SUMMARY_MODEL, lang="en")
    other = _target(db, sha="a1")
    record_call(db, other, attempt=1, outcome="ok", **_sent())              # another change's: not this one's
    assert recorded_costs(db, t) == [Decimal("0.001"), None], "in the order written, NULL kept and never read as 0"
    assert recorded_costs(db, other) == [Decimal("0.001")]


def test_a_call_is_written_once_per_change_and_attempt(db):
    t = _target(db)
    assert record_call(db, t, attempt=1, outcome="invalid", reason="words", **_sent())
    assert not record_call(db, t, attempt=1, outcome="ok", **_sent())  # a redelivered job: same row, refused
    assert record_call(db, t, attempt=2, outcome="ok", **_sent())
    assert [(r[0], r[1], r[2]) for r in _rows(db, _R, "a0")] == [(1, "invalid", "words"), (2, "ok", None)]


def test_a_second_error_row_for_one_change_finds_the_first(db):
    t = _target(db)
    assert record_call(db, t, attempt=-1, outcome="error", reason="ReadTimeout")
    assert not record_call(db, t, attempt=-1, outcome="error", reason="ConnectError")
    assert _rows(db, _R, "a0") == [(-1, "error", "ReadTimeout", None, None)]


def test_the_same_attempt_of_another_kind_of_row_is_another_row(db):
    commit = _target(db, sha="k1", kind="commit")
    pull = _target(db, sha="k2", kind="pr", pr_number=3)
    assert record_call(db, commit, attempt=0, outcome="skipped", reason="automatic")
    assert record_call(db, replace(pull, sha="k1", row_kind="pr"), attempt=0, outcome="skipped", reason="automatic")


def test_an_unmeasured_figure_is_stored_as_null_and_never_as_zero(db):
    t = _target(db)
    assert record_call(db, t, attempt=0, outcome="skipped", reason="no_files")
    assert db.execute("SELECT input_tokens, output_tokens, cost_usd, seconds, model, lang FROM summary_calls "
                      "WHERE repository_id = %s AND sha = 'a0'", (_R,)).fetchone() == (None,) * 6


def test_calls_of_reads_back_what_settled_reads(db):
    t = _target(db)
    assert calls_of(db, _R, "a0", "commit") == [] and not settled(calls_of(db, _R, "a0", "commit"))
    record_call(db, t, attempt=-1, outcome="error", reason="ReadTimeout")
    assert not settled(calls_of(db, _R, "a0", "commit"))
    record_call(db, t, attempt=1, outcome="ok", **_sent())
    got = calls_of(db, _R, "a0", "commit")
    assert [(c.attempt, c.outcome, c.reason) for c in got] == [(-1, "error", "ReadTimeout"), (1, "ok", None)]
    assert settled(got)
    assert calls_of(db, _R, "a0", "pr") == []  # the other kind of row at this sha has its own ledger


def test_backfill_calls_counts_the_calls_a_backfill_sent(db):
    inst, mine, other = 9502, 952, 953
    live = _target(db, sha="l1", repository_id=mine, installation_id=inst)
    bf = [_target(db, sha=f"b{n}", repository_id=mine, installation_id=inst, source="backfill") for n in range(1, 6)]
    elsewhere = _target(db, sha="o1", repository_id=other, installation_id=inst, source="backfill")
    foreign = _target(db, sha="f1", repository_id=954, installation_id=9503, source="backfill")
    record_call(db, live, attempt=1, outcome="ok", **_sent())                           # live: never counted
    record_call(db, bf[0], attempt=1, outcome="ok", **_sent())                          # counted
    record_call(db, bf[1], attempt=1, outcome="invalid", reason="words", **_sent())     # counted
    record_call(db, bf[1], attempt=2, outcome="ok", **_sent())                          # counted
    record_call(db, bf[2], attempt=0, outcome="skipped", reason="automatic")            # no call
    record_call(db, bf[3], attempt=-1, outcome="error", reason="ReadTimeout")           # no call
    record_call(db, bf[4], attempt=1, outcome="refused", reason="refusal")              # refused before sending: no tokens
    record_call(db, elsewhere, attempt=1, outcome="ok", **_sent())                      # counted for the installation only
    record_call(db, foreign, attempt=1, outcome="ok", **_sent())                        # another installation
    assert backfill_calls(db, inst, mine) == (3, 4)
    assert backfill_calls(db, inst, other) == (1, 4)
    assert backfill_calls(db, 9504, 955) == (0, 0)  # an installation with no rows answers zero calls, which is a count


# --- the sentence ------------------------------------------------------------------------------------------------


def _stored(db, sha, repository_id=_R):
    return db.execute("SELECT summary, summary_lang, summary_model, summary_cost_usd, change_kind FROM changes "
                      "WHERE repository_id = %s AND sha = %s", (repository_id, sha)).fetchone()


def test_a_summary_is_written_once_and_a_second_is_refused(db):
    t = _target(db)
    assert not t.has_summary
    assert write_summary(db, t, summary="Adds a retry.", kind="feat", lang="en", model=diary.SUMMARY_MODEL,
                         cost_usd=Decimal("0.002")) == 1
    assert write_summary(db, t, summary="Another.", kind="fix", lang="en", model=diary.SUMMARY_MODEL,
                         cost_usd=Decimal("0.003")) == 0
    assert _stored(db, "a0") == ("Adds a retry.", "en", diary.SUMMARY_MODEL, Decimal("0.002"), "feat")
    assert summary_target(db, _R, "a0", "commit").has_summary


def test_a_summary_with_no_priced_call_keeps_its_cost_null(db):
    t = _target(db)
    assert write_summary(db, t, summary="Adds a retry.", kind="feat", lang="en", model=diary.SUMMARY_MODEL,
                         cost_usd=None) == 1
    assert _stored(db, "a0")[3] is None


def test_a_summary_for_the_other_kind_of_row_is_refused(db):
    t = _target(db, kind="pr", pr_number=4)
    assert write_summary(db, replace(t, row_kind="commit"), summary="x y", kind="feat", lang="en",
                         model=diary.SUMMARY_MODEL, cost_usd=None) == 0
    assert _stored(db, "a0") == (None, None, None, None, None)
    assert write_summary(db, t, summary="x y", kind="feat", lang="en", model=diary.SUMMARY_MODEL, cost_usd=None) == 1


def test_a_summary_never_touches_an_auto_row(db):
    t = _target(db, change_kind="auto")
    assert write_summary(db, t, summary="Bumps a dependency.", kind="other", lang="en", model=diary.SUMMARY_MODEL,
                         cost_usd=None) == 0
    assert _stored(db, "a0") == (None, None, None, None, "auto")
    t2 = _target(db, sha="a1", change_kind="fix")  # control: the same call on a classified row writes
    assert write_summary(db, t2, summary="Fixes a crash.", kind="fix", lang="en", model=diary.SUMMARY_MODEL,
                         cost_usd=None) == 1


def test_a_summary_never_lands_on_a_pending_row(db):
    t = _target(db, state="pending", pending_pr=9)
    assert write_summary(db, t, summary="x y", kind="feat", lang="en", model=diary.SUMMARY_MODEL, cost_usd=None) == 0
    assert _stored(db, "a0")[0] is None


# --- what still wants one ----------------------------------------------------------------------------------------


def _shas(targets):
    return [t.sha for t in targets]


def test_unsummarised_skips_what_is_tried_written_automatic_pending_or_queued(db):
    inst, repo = 9511, 961
    wanted = {"w1": _T + timedelta(hours=3), "w2": _T + timedelta(hours=2), "w3": _T + timedelta(hours=1)}
    for sha, at in wanted.items():
        write_change(db, _change(installation_id=inst, repository_id=repo, sha=sha, occurred_at=at))
    skipped = {}
    for sha in ("has_ledger", "has_summary", "is_auto", "is_bot", "is_pending", "is_queued"):
        skipped[sha] = _target(db, sha=sha, repository_id=repo, installation_id=inst, occurred_at=_T + timedelta(days=1))
    record_call(db, skipped["has_ledger"], attempt=0, outcome="skipped", reason="reviews_off")
    write_summary(db, skipped["has_summary"], summary="Adds x.", kind="feat", lang="en", model="m", cost_usd=None)
    db.execute("UPDATE changes SET change_kind = 'auto' WHERE repository_id = %s AND sha = 'is_auto'", (repo,))
    db.execute("UPDATE changes SET author_is_bot = true WHERE repository_id = %s AND sha = 'is_bot'", (repo,))
    db.execute("UPDATE changes SET state = 'pending', pending_pr = 3 WHERE repository_id = %s AND sha = 'is_pending'", (repo,))
    q = skipped["is_queued"]
    assert _queue(db, inst, repo, "is_queued", "commit", "done")
    got = unsummarised(db, inst, limit=50)
    assert _shas(got) == ["w1", "w2", "w3"]  # newest first, and exactly the three: none of the six skipped is among them
    assert [t.installation_id for t in got] == [inst] * 3 and got[0].title == "a title"
    assert q.sha not in _shas(got)


def test_a_change_whose_only_ledger_row_is_an_error_is_not_offered_again(db):
    """The failed delivery holds the job's id and the operator's requeue of it is the one way back, so the catch-up must
    not offer a change that has only an `error` row (attempt -1)."""
    inst, repo = 9515, 965
    errored = _target(db, sha="e1", repository_id=repo, installation_id=inst)
    write_change(db, _change(installation_id=inst, repository_id=repo, sha="e2"))  # the positive control: no ledger row
    assert record_call(db, errored, attempt=-1, outcome="error", reason="ReadTimeout")
    assert _shas(unsummarised(db, inst, limit=10)) == ["e2"]


def test_unsummarised_honours_its_limit_and_pages_past_queued_rows(db):
    inst, repo = 9512, 962
    for n in range(7):
        write_change(db, _change(installation_id=inst, repository_id=repo, sha=f"p{n}", occurred_at=_T + timedelta(hours=n)))
    # the three newest are already in the queue: the page must reach past them, not stop on them
    for n in (6, 5, 4):
        assert _queue(db, inst, repo, f"p{n}", "commit", "pending")
    assert _shas(unsummarised(db, inst, limit=2)) == ["p3", "p2"]
    assert _shas(unsummarised(db, inst, limit=50)) == ["p3", "p2", "p1", "p0"]


def test_unsummarised_is_one_installations_and_a_delivery_of_another_kind_does_not_hide_a_row(db):
    inst, repo = 9513, 963
    write_change(db, _change(installation_id=inst, repository_id=repo, sha="n1"))
    write_change(db, _change(installation_id=9514, repository_id=964, sha="n2"))
    # a PR-kind summary delivery for the same sha is a different job from the commit's
    assert _queue(db, inst, repo, "n1", "pr", "pending")
    assert _shas(unsummarised(db, inst, limit=10)) == ["n1"]


def test_the_catch_up_names_the_lowest_allowed_installation_with_work_and_not_a_pending_one(db):
    # 1, 2 and 3 are lower than any id the rest of the suite uses.
    for inst, status in ((1, "pending"), (2, "allowed"), (3, "allowed")):
        _installation(db, inst, status)
        write_change(db, _change(installation_id=inst, repository_id=970 + inst, sha=f"c{inst}"))
    assert installation_awaiting_summaries(db) == 2  # not 1: pending; and the lowest of the two allowed
    # 2 has nothing left once its change has a ledger row, so the answer moves on to 3
    record_call(db, summary_target(db, 972, "c2", "commit"), attempt=0, outcome="skipped", reason="reviews_off")
    assert installation_awaiting_summaries(db) == 3
    # a queued delivery hides 3's only change too, and then neither allowed account has work
    assert _queue(db, 3, 973, "c3", "commit", "pending")
    assert installation_awaiting_summaries(db) not in (1, 2, 3)


def test_a_pending_installation_is_never_awaiting(db):
    _installation(db, 1, "pending")
    write_change(db, _change(installation_id=1, repository_id=981, sha="q1"))
    assert installation_awaiting_summaries(db) != 1
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 1")
    assert installation_awaiting_summaries(db) != 1, "nor one that stores no key"
    _key(db, 1)
    assert installation_awaiting_summaries(db) == 1  # the control: the same rows, once the account is allowed and stores a key


def test_an_uninstalled_installation_is_never_awaiting(db):
    _installation(db, 1, "allowed", uninstalled_days_ago=2)
    write_change(db, _change(installation_id=1, repository_id=982, sha="q2"))
    assert installation_awaiting_summaries(db) != 1


# --- a deleted change takes its ledger with it ---------------------------------------------------------------------------------


def _delivery_state(db, sha, kind, installation_id=_I, repository_id=_R):
    row = db.execute("SELECT state FROM webhook_deliveries WHERE delivery_id = %s",
                     (diary_summary_id(installation_id, repository_id, sha, kind),)).fetchone()
    return None if row is None else row[0]


def _summarised(db, sha, kind="pr", **over):
    """A change that was summarised: its row, a ledger `ok` and its finished job."""
    over.setdefault("pr_number", 12 if kind == "pr" else None)
    t = _target(db, sha, kind=kind, **over)
    assert record_call(db, t, attempt=1, outcome="ok", **_sent())
    assert write_summary(db, t, summary="one sentence", kind="feat", lang="en", model=diary.SUMMARY_MODEL, cost_usd=Decimal("0.001"))
    assert _queue(db, _I, _R, sha, kind, "done")
    return t


def _offered(db):
    return {t.sha for t in unsummarised(db, _I, limit=50)}


def test_a_forgotten_pull_change_is_summarised_again_when_it_is_recorded_again(db):
    """A diary-branch flip makes a summarised pull request a release and then a change again: the row comes back without its
    sentence, and a ledger row (and a finished job) left behind would call it settled, for ever, with only its title to show."""
    _summarised(db, "p1")
    _summarised(db, "p2")
    assert _rows(db, _R, "p1") and _delivery_state(db, "p1", "pr") == "done", "positive control: the ledger and the job are there"
    assert forget_pull_change(db, _R, pr_number=12, sha="p1") == 1
    # `p2` stands for the old behaviour: the row goes and its ledger and job stay.
    assert db.execute("DELETE FROM changes WHERE repository_id = %s AND sha = 'p2'", (_R,)).rowcount == 1
    assert _rows(db, _R, "p1") == [] and _delivery_state(db, "p1", "pr") is None
    assert _rows(db, _R, "p2") != [] and _delivery_state(db, "p2", "pr") == "done"
    for sha in ("p1", "p2"):
        _target(db, sha, kind="pr", pr_number=12)
    assert _offered(db) == {"p1"}, "p1 is summarised again; p2, with its ledger left, is not (the control)"


def test_a_forgotten_change_leaves_another_kinds_ledger_and_an_unfinished_job_alone(db):
    _summarised(db, "k1", kind="pr")
    _target_commit = _target(db, "k0", kind="commit")
    assert record_call(db, _target_commit, attempt=1, outcome="ok", **_sent())   # the commit's own, at ANOTHER sha
    live = _target(db, "k2", kind="pr", pr_number=13)
    assert _queue(db, _I, _R, "k2", "pr", "pending")                              # a job still waiting for its worker
    assert forget_pull_change(db, _R, pr_number=12, sha="k1") == 1
    assert _rows(db, _R, "k0") != [], "another change's ledger is not touched"
    assert _delivery_state(db, "k2", "pr") == "pending" and live is not None
    # the forgotten change's old job, if it had not finished, is not pulled from under a worker
    _summarised(db, "k3", kind="pr", pr_number=14)
    db.execute("UPDATE webhook_deliveries SET state = 'claimed' WHERE delivery_id = %s", (diary_summary_id(_I, _R, "k3", "pr"),))
    assert forget_pull_change(db, _R, pr_number=14, sha="k3") == 1
    assert _rows(db, _R, "k3") == [] and _delivery_state(db, "k3", "pr") == "claimed"


def test_every_other_delete_of_a_change_takes_its_ledger_too(db):
    """`fold_pending`, `drop_pending` and a release pull request's removal of the commit it brought."""
    shas = {}
    for name, kind_args in (("fold", dict(pending_pr=77)), ("drop", {}), ("release", {})):
        sha = f"d-{name}"
        shas[name] = sha
        t = _target(db, sha, kind="commit", state="pending", **kind_args)
        assert record_call(db, t, attempt=0, outcome="skipped", reason="no_files")
        assert _queue(db, _I, _R, sha, "commit", "done")
    keep = _target(db, "d-keep", kind="commit", state="pending")
    assert record_call(db, keep, attempt=0, outcome="skipped", reason="no_files")
    assert all(_rows(db, _R, sha) for sha in shas.values()), "positive control: every ledger is there"

    assert fold_pending(db, _R, pr_number=77) == 1
    assert drop_pending(db, _R, [shas["drop"]]) == 1
    assert _rows(db, _R, shas["fold"]) == [] and _rows(db, _R, shas["drop"]) == []
    # a release pull request that brought the commit: the same sha, now a marker and not a change
    final = _target(db, shas["release"], kind="commit", state="final", branch="dev")
    assert final.sha == shas["release"]
    write_release(db, installation_id=_I, repository_id=_R, sha=shas["release"], released_at=_T, pr_number=5,
                  default_branch="dev", merged_at=_T)
    assert _rows(db, _R, shas["release"]) == [] and _delivery_state(db, shas["release"], "commit") is None
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = %s AND sha = ANY(%s)",
                      (_R, list(shas.values()))).fetchone() == (0,)
    assert _rows(db, _R, "d-keep") != [], "a change nobody deleted keeps its ledger"
