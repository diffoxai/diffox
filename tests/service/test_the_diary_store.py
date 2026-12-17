"""The repo diary's store, against a real Postgres: its dedup, the fold, the markers and the sweep.

Every claim here is about what the database does with a row, so the `db` fixture is used and nothing is mocked. Each
test names the behaviour it guards and fails when that behaviour is removed from `diffox.service.diary_store`.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.service.diary_store import (  # noqa: E402 - after the importorskip, on purpose
    Change,
    advance_backfill,
    backfill_of,
    backfill_state,
    fill_stats,
    finalize_pending,
    finish_backfill,
    drop_pending,
    fold_pending,
    forget_tag,
    forget_uninstalled_diary,
    installation_state,
    move_repository_rows,
    known_shas,
    latest_review_id,
    open_backfill,
    pending_due,
    pending_subjects,
    record_call,
    reopen_backfill,
    store_branches,
    summary_target,
    stored_branches,
    write_change,
    write_release,
)

_T = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def _commit(**over) -> Change:
    base = Change(
        installation_id=7, repository_id=501, repo="acme/widgets", sha="c0", branch="dev", kind="commit",
        state="final", source="live", pr_number=None, pending_pr=None, title="a title", author_login="ada",
        author_name="Ada", author_is_bot=False, merged_by_login=None, occurred_at=_T, utc_offset=60,
        files_changed=3, additions=10, deletions=2, paths=("src/diffox/service/a.py",), change_kind=None,
        review_id=None,
    )
    return replace(base, **over)


def _pr(**over) -> Change:
    return _commit(**{"kind": "pr", "state": "final", "pr_number": 12, "merged_by_login": "bob", **over})


def _read(db, sha: str, repository_id: int = 501):
    return db.execute(
        "SELECT kind, pr_number, files_changed FROM changes WHERE repository_id = %s AND sha = %s",
        (repository_id, sha),
    ).fetchone()


def _ledger(db, repository_id: int, sha: str, installation_id: int) -> None:
    """One summary-ledger row for a change this file wrote, through the store's own readers and writers."""
    target = summary_target(db, repository_id, sha, "commit")
    assert target is not None and target.installation_id == installation_id
    assert record_call(db, target, attempt=0, outcome="skipped", reason="automatic")


def _ledger_installations(db, repository_ids) -> set:
    return {r[0] for r in db.execute("SELECT installation_id FROM summary_calls WHERE repository_id = ANY(%s)",
                                     (list(repository_ids),))}


def _installed(db, installation_id: int, uninstalled_days_ago: Optional[int]) -> None:
    db.execute(
        "INSERT INTO installations (installation_id, account_login, uninstalled_at) "
        "VALUES (%s, %s, CASE WHEN %s::int IS NULL THEN NULL ELSE now() - make_interval(days => %s::int) END)",
        (installation_id, f"acct{installation_id}", uninstalled_days_ago, uninstalled_days_ago),
    )


def test_a_pr_change_overwrites_a_commit_change_and_never_the_reverse(db):
    assert write_change(db, _commit(sha="m1", state="pending"))
    assert write_change(db, _pr(sha="m1", pr_number=12, files_changed=7))
    assert not write_change(db, _commit(sha="m1", state="pending"))  # refused: the PR row stays
    assert _read(db, "m1") == ("pr", 12, 7)


def test_a_commit_write_refreshes_a_pending_commit_and_never_a_final_one(db):
    write_change(db, _commit(sha="p0", state="pending", files_changed=1))
    assert write_change(db, _commit(sha="p0", state="pending", title="newer", files_changed=4))  # positive control
    assert db.execute("SELECT files_changed, title FROM changes WHERE sha='p0'").fetchone() == (4, "newer")
    write_change(db, _commit(sha="c1", state="final", files_changed=2))
    assert not write_change(db, _commit(sha="c1", state="pending", files_changed=9))
    assert db.execute("SELECT state, files_changed FROM changes WHERE sha='c1'").fetchone() == ("final", 2)


def test_a_pull_request_written_twice_keeps_what_a_later_stage_wrote(db):
    write_change(db, _pr(sha="m2"))
    db.execute("UPDATE changes SET summary='s', summary_lang='en', summary_model='m', summary_cost_usd=0.01, "
               "change_kind='feat' WHERE sha='m2'")
    write_change(db, _pr(sha="m2", source="backfill"))
    assert db.execute("SELECT summary, change_kind, source, summary_lang, summary_model, summary_cost_usd "
                      "FROM changes WHERE sha='m2'").fetchone() == ("s", "feat", "live", "en", "m", Decimal("0.01"))


def test_a_row_that_changes_kind_loses_the_summary_that_described_the_other(db):
    write_change(db, _commit(sha="m3", state="pending"))
    db.execute("UPDATE changes SET summary='s', summary_lang='en', summary_model='m', summary_cost_usd=0.01, "
               "change_kind='feat' WHERE sha='m3'")
    write_change(db, _pr(sha="m3", change_kind="fix"))
    assert db.execute("SELECT kind, summary, summary_lang, summary_model, summary_cost_usd, change_kind "
                      "FROM changes WHERE sha='m3'").fetchone() == ("pr", None, None, None, None, "fix")


def test_a_write_that_did_not_measure_does_not_erase_a_measurement_of_the_same_kind(db):
    write_change(db, _pr(sha="e1", files_changed=5, additions=9, deletions=1, paths=("src/diffox/service/a.py",),
                         review_id=None))
    write_change(db, _pr(sha="e1", source="backfill", files_changed=None, additions=None, deletions=None,
                         paths=None))
    assert db.execute("SELECT files_changed, additions, deletions, paths, areas FROM changes "
                      "WHERE sha='e1'").fetchone() == (5, 9, 1, ["src/diffox/service/a.py"], ["service"])


def test_a_pull_request_never_inherits_the_measurements_of_the_commit_it_replaced(db):
    write_change(db, _commit(sha="e2", state="pending", files_changed=5, additions=9, deletions=1,
                             paths=("src/diffox/service/a.py",)))
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel) "
               "VALUES ('rv', 7, 'acme/widgets', 12, 'h', '{}'::jsonb)")
    write_change(db, _commit(sha="e3", state="pending", review_id="rv"))
    write_change(db, _pr(sha="e2", files_changed=None, additions=None, deletions=None, paths=None))
    write_change(db, _pr(sha="e3", review_id=None))
    assert db.execute("SELECT files_changed, additions, deletions, paths, areas FROM changes "
                      "WHERE sha='e2'").fetchone() == (None, None, None, None, None)
    assert db.execute("SELECT review_id FROM changes WHERE sha='e3'").fetchone() == (None,)


def test_the_fold_drops_the_pending_commits_of_the_pull_request(db):
    write_change(db, _commit(sha="f1", state="pending", pending_pr=12))
    write_change(db, _commit(sha="f2", state="pending", pending_pr=None))
    write_change(db, _commit(sha="f3", state="final", pending_pr=12))
    write_change(db, _commit(sha="f4", state="pending", pending_pr=13))
    write_change(db, _commit(repository_id=502, sha="f5", state="pending", pending_pr=12))  # same PR number elsewhere
    assert fold_pending(db, 501, pr_number=12) == 1
    assert {r[0] for r in db.execute("SELECT sha FROM changes WHERE repository_id = 501")} == {"f2", "f3", "f4"}
    assert _read(db, "f5", repository_id=502) is not None


def test_known_shas_are_changes_and_release_pull_request_markers_never_a_tag_alone(db):
    write_change(db, _commit(sha="k1", state="pending"))
    write_release(db, installation_id=7, repository_id=501, sha="k2", released_at=_T, default_branch="dev", merged_at=_T, pr_number=40)
    write_release(db, installation_id=7, repository_id=501, sha="k5", released_at=_T, tag="v1")  # a tag alone
    write_change(db, _commit(repository_id=502, sha="k3"))
    assert known_shas(db, 501, ["k1", "k2", "k3", "k4", "k5"]) == {"k1", "k2"}
    assert known_shas(db, 501, []) == set()


def test_a_release_pull_request_removes_a_commit_change_at_its_sha_and_a_tag_does_not(db):
    write_change(db, _commit(sha="r2", state="final"))
    write_change(db, _commit(sha="t2", state="final"))
    write_change(db, _commit(repository_id=502, sha="r2", state="final"))  # the same sha in another repository
    write_release(db, installation_id=7, repository_id=501, sha="r2", released_at=_T, default_branch="dev", merged_at=_T, pr_number=41)
    write_release(db, installation_id=7, repository_id=501, sha="t2", released_at=_T, tag="v2")
    assert _read(db, "r2") is None and _read(db, "t2") is not None
    assert _read(db, "r2", repository_id=502) is not None


def test_a_release_pull_request_removes_a_commit_change_on_the_default_branch_whenever_it_landed(db):
    write_change(db, _commit(sha="b1", state="final", branch="main", occurred_at=_T - timedelta(days=1)))
    write_release(db, installation_id=7, repository_id=501, sha="b1", released_at=_T, default_branch="main",
                  merged_at=_T, pr_number=41)
    assert _read(db, "b1") is None


def test_a_release_pull_request_removes_a_commit_change_elsewhere_only_if_it_arrived_after_the_merge(db):
    write_change(db, _commit(sha="b2", state="final", branch="dev", occurred_at=_T - timedelta(hours=1)))  # was there
    write_change(db, _commit(sha="b3", state="final", branch="dev", occurred_at=_T + timedelta(hours=1)))  # brought
    for sha, number in (("b2", 42), ("b3", 43)):
        write_release(db, installation_id=7, repository_id=501, sha=sha, released_at=_T, default_branch="main",
                      merged_at=_T, pr_number=number)
    assert _read(db, "b2") is not None
    assert _read(db, "b3") is None


def test_a_release_pull_request_must_name_the_default_branch_and_its_own_merge_time(db):
    with pytest.raises(ValueError):
        write_release(db, installation_id=7, repository_id=501, sha="b4", released_at=_T, merged_at=_T, pr_number=43)
    with pytest.raises(ValueError):
        write_release(db, installation_id=7, repository_id=501, sha="b4", released_at=_T, default_branch="main",
                      pr_number=43)


def test_a_marker_keeps_the_merge_time_of_the_first_pull_request_write_and_a_tag_alone_has_none(db):
    write_release(db, installation_id=7, repository_id=501, sha="m1", released_at=_T, tag="v1")
    write_release(db, installation_id=7, repository_id=501, sha="m2", released_at=_T, default_branch="main",
                  merged_at=_T, pr_number=44)
    write_release(db, installation_id=7, repository_id=501, sha="m2", released_at=_T, default_branch="main",
                  merged_at=_T + timedelta(hours=5), pr_number=44)
    assert db.execute("SELECT sha, merged_at FROM releases WHERE sha IN ('m1', 'm2') ORDER BY sha").fetchall() == [
        ("m1", None), ("m2", _T)]


def test_a_release_marker_is_known_to_a_branch_only_once_the_release_had_merged(db):
    write_release(db, installation_id=7, repository_id=501, sha="n1", released_at=_T - timedelta(days=3), tag="v0")
    write_release(db, installation_id=7, repository_id=501, sha="n1", released_at=_T, default_branch="main",
                  merged_at=_T, pr_number=45)
    write_change(db, _commit(sha="n2"))
    before, after = _T - timedelta(minutes=1), _T + timedelta(minutes=1)
    assert known_shas(db, 501, ["n1", "n2"]) == {"n1", "n2"}  # no time given: the plain answer
    assert known_shas(db, 501, ["n1", "n2"], reached_at=after) == {"n1", "n2"}
    assert known_shas(db, 501, ["n1", "n2"], reached_at=before) == {"n2"}  # a change always counts, a marker not yet


def test_pending_rows_are_due_after_ten_minutes(db):
    write_change(db, _commit(sha="p1", state="pending"))
    db.execute("UPDATE changes SET created_at = now() - interval '599 seconds' WHERE sha = 'p1'")
    assert pending_due(db, 501) == []
    db.execute("UPDATE changes SET created_at = now() - interval '601 seconds' WHERE sha = 'p1'")
    assert pending_due(db, 501) == [("p1", True, "dev")]
    write_change(db, _commit(repository_id=502, sha="p2", state="pending"))  # due as well, but not in 501
    db.execute("UPDATE changes SET created_at = now() - interval '601 seconds' WHERE sha = 'p2'")
    assert pending_due(db, 501) == [("p1", True, "dev")] and pending_due(db, 502) == [("p2", True, "dev")]


def test_pending_rows_come_oldest_first_and_say_whether_their_paths_were_read(db):
    write_change(db, _commit(sha="n2", state="pending", paths=None, branch="main"))
    write_change(db, _commit(sha="n1", state="pending"))
    write_change(db, _commit(sha="n3", state="final"))  # final: never due
    db.execute("UPDATE changes SET created_at = now() - interval '2000 seconds' WHERE sha = 'n1'")
    db.execute("UPDATE changes SET created_at = now() - interval '900 seconds' WHERE sha IN ('n2', 'n3')")
    assert pending_due(db, 501) == [("n1", True, "dev"), ("n2", False, "main")]
    assert pending_due(db, 501, limit=1) == [("n1", True, "dev")]


def test_finalizing_settles_pending_rows_and_dropping_deletes_only_pending_commits(db):
    write_change(db, _commit(sha="g1", state="pending", pending_pr=9))
    write_change(db, _commit(sha="g2", state="pending"))
    write_change(db, _commit(sha="g3", state="final"))
    for sha in ("g1", "g2"):  # the same shas pending in another repository
        write_change(db, _commit(repository_id=502, sha=sha, state="pending", pending_pr=9))
    assert finalize_pending(db, 501, ["g1", "g3"]) == 1
    assert db.execute("SELECT state, pending_pr FROM changes WHERE sha='g1' AND repository_id = 501").fetchone() == ("final", None)
    assert drop_pending(db, 501, ["g2", "g3"]) == 1  # g3 is final: stays
    assert {r[0] for r in db.execute("SELECT sha FROM changes WHERE sha LIKE 'g%' AND repository_id = 501")} == {
        "g1", "g3"}
    assert db.execute("SELECT sha, state FROM changes WHERE repository_id = 502 ORDER BY sha").fetchall() == [
        ("g1", "pending"), ("g2", "pending")]
    assert finalize_pending(db, 501, []) == 0 and drop_pending(db, 501, []) == 0


def test_filling_stats_writes_counts_paths_and_areas_and_keeps_what_it_was_not_given(db):
    write_change(db, _commit(sha="s1", state="pending", files_changed=None, additions=None, deletions=None, paths=None))
    fill_stats(db, 501, "s1", additions=4, deletions=0, files_changed=2, paths=("doc/a.md", "src/diffox/service/x.py"))
    assert db.execute("SELECT additions, deletions, files_changed, paths, areas FROM changes "
                      "WHERE sha='s1'").fetchone() == (4, 0, 2, ["doc/a.md", "src/diffox/service/x.py"],
                                                       ["docs", "service"])
    fill_stats(db, 501, "s1", additions=None, deletions=None, files_changed=None, paths=None)
    assert db.execute("SELECT additions, files_changed FROM changes WHERE sha='s1' AND repository_id = 501"
                      ).fetchone() == (4, 2)


def test_filling_stats_writes_the_kind_the_caller_derived_from_them_and_keeps_it_when_given_none(db):
    for sha in ("z1", "z2", "z3"):
        write_change(db, _commit(sha=sha, state="pending", files_changed=None, additions=None, deletions=None,
                                 paths=None, change_kind="other"))
    fill_stats(db, 501, "z1", additions=0, deletions=0, files_changed=0, paths=(), change_kind="auto")
    fill_stats(db, 501, "z2", additions=1, deletions=0, files_changed=1, paths=("README.md",), change_kind="docs")
    fill_stats(db, 501, "z3", additions=1, deletions=0, files_changed=1, paths=("src/a.py",))
    assert db.execute("SELECT sha, change_kind FROM changes WHERE sha IN ('z1', 'z2', 'z3') ORDER BY sha"
                      ).fetchall() == [("z1", "auto"), ("z2", "docs"), ("z3", "other")]


def test_pending_subjects_are_the_title_and_author_of_pending_commits_only(db):
    write_change(db, _commit(sha="u1", state="pending", title="a title", author_login="ada", author_name="Ada L"))
    write_change(db, _commit(sha="u2", state="final"))
    assert pending_subjects(db, 501, ["u1", "u2", "u3"]) == {"u1": ("a title", "ada", "Ada L")}
    assert pending_subjects(db, 501, []) == {}


def test_filling_stats_is_scoped_to_its_repository(db):
    for repo in (501, 502):
        write_change(db, _commit(repository_id=repo, sha="s2", state="pending", files_changed=None, additions=None,
                                 deletions=None, paths=None))
    assert fill_stats(db, 501, "s2", additions=4, deletions=1, files_changed=2, paths=("src/a.py",)) == 1
    assert db.execute("SELECT files_changed, paths FROM changes WHERE repository_id = 502").fetchone() == (None, None)


def test_filling_stats_never_replaces_the_totals_of_a_pull_request_that_took_the_row(db):
    write_change(db, _commit(sha="s3", state="pending"))
    write_change(db, _pr(sha="s3", files_changed=7, additions=70, deletions=7, paths=("src/diffox/service/a.py",)))
    assert fill_stats(db, 501, "s3", additions=1, deletions=1, files_changed=1, paths=("docs/x.txt",)) == 0
    assert db.execute("SELECT kind, files_changed, additions, deletions, paths FROM changes "
                      "WHERE sha='s3'").fetchone() == ("pr", 7, 70, 7, ["src/diffox/service/a.py"])
    write_change(db, _commit(sha="s4", state="final", files_changed=3))  # a settled commit is not filled either
    assert fill_stats(db, 501, "s4", additions=1, deletions=1, files_changed=1, paths=None) == 0
    assert _read(db, "s4")[2] == 3


def test_areas_are_derived_from_the_paths_written(db):
    write_change(db, _commit(sha="a1", paths=("src/diffox/service/x.py", "doc/a.md")))
    assert db.execute("SELECT areas FROM changes WHERE sha='a1'").fetchone()[0] == ["service", "docs"]


def test_paths_are_stored_through_kept_paths(db):
    paths = tuple(f"src/diffox/service/f{i}.py" for i in range(310)) + ("src/diffox/service/f0.py",)
    write_change(db, _commit(sha="a2", paths=paths))
    assert db.execute("SELECT cardinality(paths) FROM changes WHERE sha='a2'").fetchone()[0] == 300


def test_unread_paths_are_null_and_not_an_empty_list(db):
    write_change(db, _commit(sha="a3", paths=None))
    assert db.execute("SELECT paths, areas FROM changes WHERE sha='a3'").fetchone() == (None, None)


def test_a_release_pull_request_and_its_tag_are_one_marker(db):
    write_release(db, installation_id=7, repository_id=501, sha="r1", released_at=_T, default_branch="dev", merged_at=_T, pr_number=40)
    write_release(db, installation_id=7, repository_id=501, sha="r1", released_at=_T, tag="v0.107")
    assert db.execute("SELECT tag, pr_number FROM releases WHERE sha='r1'").fetchall() == [("v0.107", 40)]


def test_a_marker_is_the_same_whichever_write_came_first(db):
    write_release(db, installation_id=7, repository_id=501, sha="o1", released_at=_T, tag="v1")
    write_release(db, installation_id=7, repository_id=501, sha="o1", released_at=_T + timedelta(hours=1), default_branch="dev", merged_at=_T, pr_number=3)
    write_release(db, installation_id=7, repository_id=501, sha="o2", released_at=_T + timedelta(hours=1), default_branch="dev", merged_at=_T, pr_number=4)
    write_release(db, installation_id=7, repository_id=501, sha="o2", released_at=_T, tag="v2")
    assert db.execute("SELECT sha, tag, pr_number, released_at FROM releases WHERE sha IN ('o1','o2') "
                      "ORDER BY sha").fetchall() == [("o1", "v1", 3, _T), ("o2", "v2", 4, _T)]


def test_a_deleted_tag_is_cleared_and_a_marker_nothing_else_holds_goes(db):
    write_release(db, installation_id=7, repository_id=501, sha="d1", released_at=_T, tag="v9", default_branch="dev", merged_at=_T, pr_number=5)
    write_release(db, installation_id=7, repository_id=501, sha="d2", released_at=_T, tag="v9b")
    write_release(db, installation_id=8, repository_id=502, sha="d3", released_at=_T, tag="v9", default_branch="dev", merged_at=_T, pr_number=6)
    write_release(db, installation_id=8, repository_id=502, sha="d4", released_at=_T, tag="v9b")  # same tags elsewhere
    assert forget_tag(db, 501, "v9") == 1 and forget_tag(db, 501, "v9b") == 1
    assert db.execute("SELECT sha, tag, pr_number FROM releases WHERE repository_id = 501").fetchall() == [
        ("d1", None, 5)]
    assert db.execute("SELECT sha, tag, pr_number FROM releases WHERE repository_id = 502 ORDER BY sha").fetchall() == [
        ("d3", "v9", 6), ("d4", "v9b", None)]


def test_the_sweep_deletes_thirty_days_after_uninstall_and_not_before(db):
    _installed(db, 71, uninstalled_days_ago=31)
    _installed(db, 72, uninstalled_days_ago=29)
    _installed(db, 73, None)
    for inst, repo in ((71, 601), (72, 602), (73, 603)):
        write_change(db, _commit(installation_id=inst, repository_id=repo, sha=f"s{inst}"))
        write_release(db, installation_id=inst, repository_id=repo, sha=f"s{inst}", released_at=_T, tag="v")
        store_branches(db, installation_id=inst, repository_id=repo, default_branch="main", diary_branch="dev",
                       counted=None)
        open_backfill(db, installation_id=inst, repository_id=repo, repo="a/b", since=_T)
        _ledger(db, repo, f"s{inst}", inst)
    assert forget_uninstalled_diary(db) == 5  # one row of each of the five tables, for 71
    for table in ("changes", "releases", "diary_branches", "diary_backfills", "summary_calls"):
        got = {r[0] for r in db.execute(f"SELECT installation_id FROM {table} WHERE repository_id IN (601,602,603)")}
        assert got == {72, 73}, table


def test_the_sweep_leaves_a_repository_the_new_installation_now_owns(db):
    _installed(db, 81, uninstalled_days_ago=31)
    _installed(db, 82, None)
    write_change(db, _commit(installation_id=81, repository_id=701, sha="z1"))
    write_change(db, _commit(installation_id=81, repository_id=701, sha="z2", state="final"))
    write_release(db, installation_id=81, repository_id=701, sha="z3", released_at=_T, tag="v1")
    write_change(db, _pr(installation_id=82, repository_id=701, sha="z1"))  # same repository, reinstalled
    assert db.execute("SELECT installation_id FROM changes "
                      "WHERE repository_id = 701 AND sha = 'z1'").fetchone() == (82,)  # the PR write moved it
    _ledger(db, 701, "z2", 81)
    open_backfill(db, installation_id=82, repository_id=701, repo="acme/moved", since=_T)  # moves z2, z3 and the ledger
    assert _ledger_installations(db, [701]) == {82}
    forget_uninstalled_diary(db)
    assert _ledger_installations(db, [701]) == {82}  # the sweep of 81 left it
    assert _read(db, "z1", repository_id=701) is not None and _read(db, "z2", repository_id=701) is not None
    assert db.execute("SELECT installation_id FROM releases WHERE repository_id = 701").fetchall() == [(82,)]


def test_the_sweep_keeps_every_repository_a_live_installation_holds_and_deletes_the_rest(db):
    _installed(db, 85, uninstalled_days_ago=31)
    _installed(db, 86, None)
    for repo, sha in ((711, "y1"), (712, "y2")):
        write_change(db, _commit(installation_id=85, repository_id=repo, sha=sha))
        write_release(db, installation_id=85, repository_id=repo, sha=sha + "r", released_at=_T, tag="v1")
        store_branches(db, installation_id=85, repository_id=repo, default_branch="main", diary_branch="dev",
                       counted=None)
        open_backfill(db, installation_id=85, repository_id=repo, repo="a/b", since=_T)
        _ledger(db, repo, sha, 85)
    write_change(db, _commit(installation_id=86, repository_id=711, sha="y3"))  # the live one holds 711 only
    # Three more repositories whose old rows sit in `changes` while the live installation holds one row of another
    # table only: any diary table protects the repository, not just `changes`.
    for repo in (713, 714, 715):
        write_change(db, _commit(installation_id=85, repository_id=repo, sha=f"k{repo}"))
    write_release(db, installation_id=86, repository_id=713, sha="y4", released_at=_T, tag="v1")
    store_branches(db, installation_id=86, repository_id=714, default_branch="main", diary_branch="dev", counted=None)
    db.execute("INSERT INTO diary_backfills (installation_id, repository_id, repo, state, since, chunks, recorded) "
               "VALUES (86, 715, 'a/b', 'queued', %s, 0, 0)", (_T,))  # not open_backfill: that would move the rows
    assert forget_uninstalled_diary(db) == 5  # 712 in all five tables: the positive control
    for table in ("changes", "releases", "diary_branches", "diary_backfills", "summary_calls"):
        assert db.execute(f"SELECT count(*) FROM {table} WHERE repository_id = 712").fetchone() == (0,), table
        assert db.execute(f"SELECT count(*) FROM {table} WHERE repository_id = 711 AND installation_id = 85"
                          ).fetchone() == (1,), table
    assert {r[0] for r in db.execute("SELECT repository_id FROM changes WHERE installation_id = 85")} == {
        711, 713, 714, 715}


def test_moving_a_repository_moves_its_rows_to_whichever_installation_holds_it(db):
    write_change(db, _commit(installation_id=7, repository_id=721, sha="v1"))
    write_release(db, installation_id=7, repository_id=721, sha="v1r", released_at=_T, tag="v1")
    store_branches(db, installation_id=7, repository_id=721, default_branch="main", diary_branch="dev", counted=None)
    write_change(db, _commit(installation_id=7, repository_id=722, sha="v2"))  # another repository: not moved
    _ledger(db, 721, "v1", 7)
    _ledger(db, 722, "v2", 7)
    assert move_repository_rows(db, 9, 721) == 4  # the change, the marker, the branches and the ledger row
    assert move_repository_rows(db, 9, 721) == 0  # nothing left to move
    assert _ledger_installations(db, [721]) == {9} and _ledger_installations(db, [722]) == {7}
    assert db.execute("SELECT installation_id FROM changes WHERE repository_id = 722").fetchone() == (7,)
    assert db.execute("SELECT installation_id FROM changes WHERE repository_id = 721").fetchone() == (9,)


def test_a_reinstall_moves_the_stored_branches_too(db):
    _installed(db, 91, uninstalled_days_ago=31)
    _installed(db, 92, None)
    store_branches(db, installation_id=91, repository_id=801, default_branch="main", diary_branch="dev", counted=12)
    open_backfill(db, installation_id=92, repository_id=801, repo="acme/b", since=_T)
    forget_uninstalled_diary(db)
    assert stored_branches(db, 801) is not None
    assert db.execute("SELECT installation_id FROM diary_branches WHERE repository_id = 801").fetchone() == (92,)


def test_opening_a_backfill_twice_adds_one_row_and_says_so(db):
    assert open_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", since=_T)
    assert not open_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", since=_T)
    row = backfill_of(db, 7, 501)
    assert (row.state, row.cursor, row.chunks, row.recorded, row.since) == ("queued", None, 0, 0, _T)
    assert backfill_of(db, 7, 999) is None


def test_a_finished_backfill_reopens_and_a_running_one_only_rewinds(db):
    later = _T + timedelta(days=1)
    open_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", since=_T)
    assert advance_backfill(db, 7, 501, cursor="c", recorded=5) == 1 and backfill_of(db, 7, 501).state == "running"
    assert reopen_backfill(db, 7, 501, since=later) is None  # its running chain reads the rewind
    assert (backfill_of(db, 7, 501).cursor, backfill_of(db, 7, 501).since) == (None, later)
    finish_backfill(db, 7, 501, state="done", recorded=5)
    assert reopen_backfill(db, 7, 501, since=later) == 2
    assert (backfill_of(db, 7, 501).state, backfill_of(db, 7, 501).recorded) == ("queued", 0)
    assert reopen_backfill(db, 7, 999, since=later) is None  # no backfill: nothing to reopen


def test_finishing_a_backfill_records_how_it_ended(db):
    open_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", since=_T)
    advance_backfill(db, 7, 501, cursor="c1", recorded=3)
    finish_backfill(db, 7, 501, state="failed", recorded=3, error="rate limited")
    assert db.execute("SELECT state, cursor, error, cut, finished_at IS NOT NULL FROM diary_backfills "
                      "WHERE repository_id = 501").fetchone() == ("failed", "c1", "rate limited", False, True)
    finish_backfill(db, 7, 501, state="done", recorded=9, cut=True)
    assert db.execute("SELECT state, cursor, recorded, cut FROM diary_backfills "
                      "WHERE repository_id = 501").fetchone() == ("done", None, 9, True)
    with pytest.raises(ValueError):
        finish_backfill(db, 7, 501, state="running", recorded=9)
    with pytest.raises(LookupError):
        finish_backfill(db, 7, 999, state="done", recorded=0)
    with pytest.raises(LookupError):
        advance_backfill(db, 7, 999, cursor="x", recorded=0)


def test_stored_branches_are_read_back_and_replaced_by_the_next_derivation(db):
    assert stored_branches(db, 501) is None
    first = store_branches(db, installation_id=7, repository_id=501, default_branch="main", diary_branch="dev",
                           counted=31)
    assert (first.default, first.diary) == ("main", "dev") and stored_branches(db, 501) == first
    second = store_branches(db, installation_id=8, repository_id=501, default_branch="main", diary_branch="main",
                            counted=None)
    assert (second.diary, stored_branches(db, 501).diary) == ("main", "main")
    assert db.execute("SELECT installation_id, counted FROM diary_branches "
                      "WHERE repository_id = 501").fetchone() == (8, None)


def test_the_installation_state_is_the_status_of_an_installed_one(db):
    _installed(db, 61, None)
    _installed(db, 62, 3)
    db.execute("UPDATE installations SET status = 'allowed' WHERE installation_id = 61")
    assert installation_state(db, 61) == "allowed"
    assert installation_state(db, 62) is None  # uninstalled
    assert installation_state(db, 63) is None  # never seen


def _review(db, rid: str, completed: bool, age_s: int, *, installation_id: int = 7, repo: str = "acme/widgets",
            pr: int = 12) -> None:
    db.execute(
        "INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, completed, created_at) "
        "VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, %s, now() - make_interval(secs => %s))",
        (rid, installation_id, repo, pr, rid, completed, age_s),
    )


def test_the_latest_review_is_the_newest_completed_one(db):
    _review(db, "old", True, 300)
    _review(db, "new", True, 100)
    _review(db, "newest-unfinished", False, 10)
    # NEWER, AND NOT THIS PULL REQUEST'S: the same number in another repository, and the same repository and number
    # under another installation (a reinstall's old id). Each would be the answer to a query that dropped its filter.
    _review(db, "other-repo", True, 5, repo="acme/gadgets")
    _review(db, "other-installation", True, 5, installation_id=8)
    assert latest_review_id(db, 7, "acme/widgets", 12) == "new"
    assert latest_review_id(db, 7, "acme/gadgets", 12) == "other-repo"  # the control: the colliding rows are readable
    assert latest_review_id(db, 8, "acme/widgets", 12) == "other-installation"
    assert latest_review_id(db, 7, "acme/widgets", 13) is None


def test_two_reviews_stamped_at_one_instant_are_told_apart_by_their_id(db):
    """`now()` is the transaction's start, so two reviews written in one transaction share `created_at`: without a
    last key the answer would be whichever row the plan met first. BOTH INSERTION ORDERS, because which one a plan
    meets first is the plan's (a heap scan meets the first written, a backward index scan the last): whichever it is,
    an answer in scan order is wrong for one of the two pull requests."""
    for pr, order in ((14, ("tie-a", "tie-b")), (15, ("tie-d", "tie-c"))):
        for rid in order:
            _review(db, rid, True, 100, pr=pr)
        assert db.execute("SELECT count(DISTINCT created_at) FROM reviews WHERE pr = %s AND repo = 'acme/widgets' "
                          "AND installation_id = 7", (pr,)).fetchone() == (1,)  # the control: they do tie
    assert (latest_review_id(db, 7, "acme/widgets", 14), latest_review_id(db, 7, "acme/widgets", 15)) == (
        "tie-b", "tie-d")


def test_a_backfill_s_state_is_read_back_and_none_means_no_row(db):
    assert backfill_state(db, 7, 501) is None
    open_backfill(db, installation_id=7, repository_id=501, repo="acme/widgets", since=_T)
    assert backfill_state(db, 7, 501) == "queued"
    advance_backfill(db, 7, 501, cursor="c", recorded=1)
    assert backfill_state(db, 7, 501) == "running"
