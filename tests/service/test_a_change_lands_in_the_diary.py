"""The diary's live jobs against a real Postgres: a push, a merged pull request and the settle that follows a push.

What is asserted is the rows the jobs leave in `changes` and `releases` and the jobs they queue, with GitHub replaced by
the one fake in `diary_fakes.py`. Each test names the behaviour it guards and fails when that behaviour is removed from
`diffox.service.diary_jobs`.
"""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")
pytest.importorskip("fastapi", reason="the `service` extra is not installed")

from diffox.service import diary, diary_jobs, diary_store, github, handler, queue  # noqa: E402
from diffox.service.diary_jobs import ensure_branches  # noqa: E402
from diffox.service.identity import diary_settle_id  # noqa: E402
from diffox.service.settings import Settings  # noqa: E402
from diffox.service.states import DIARY_KINDS, KIND_DIARY_PUSH, KIND_DIARY_SUMMARY  # noqa: E402
from diffox.service.worker import WorkerError  # noqa: E402
from tests.service.diary_fakes import (  # noqa: E402
    _AFTER_MERGE, _BEFORE_MERGE, _HEAD_TIME, P, _age, _age_branches, _change, _delivery, _job, _merged,
    _pr_job, _pulls, _push_job, _release, _run, _seed, _settle_job, _status, _uninstalled,
)


def test_a_merged_pull_request_is_one_change_with_its_own_totals(db, gh):
    gh.pull = _merged(number=12, base="dev", head="feat/a", sha="m1", changed_files=9, additions=40, deletions=3,
                      author="ana", merged_by="mert", offset=180)  # a rebase of 3 commits: the PR's totals
    _run(db, _pr_job(inst=7, repo_id=501, number=12), gh)
    assert _change(db, "m1") == dict(kind="pr", state="final", pr_number=12, files_changed=9, additions=40,
                                     deletions=3, author_login="ana", merged_by_login="mert", utc_offset=180,
                                     change_kind="other")


def test_a_release_is_a_marker_and_never_a_change(db, gh):
    gh.pull = _merged(number=40, base="main", head="dev", sha="r1")
    _run(db, _pr_job(inst=7, repo_id=501, number=40), gh)
    assert _change(db, "r1") is None
    assert _release(db, "r1") == (None, 40)


def test_a_hotfix_into_the_default_branch_is_a_change_and_a_feature_to_feature_merge_is_nothing(db, gh):
    gh.pull = _merged(number=41, base="main", head="hotfix/x", sha="h1")
    _run(db, _pr_job(7, 501, 41), gh)
    gh.pull = _merged(number=42, base="feat/a", head="feat/b", sha="x1")
    _run(db, _pr_job(7, 501, 42), gh)
    assert _change(db, "h1")["kind"] == "pr"
    assert _change(db, "x1") is None


def test_a_bot_s_change_and_a_zero_file_absorb_are_automatic(db, gh):
    gh.pull = _merged(number=43, base="dev", head="dependabot/x", sha="b1", author="dependabot[bot]")
    _run(db, _pr_job(7, 501, 43), gh)
    gh.pull = _merged(number=44, base="dev", head="chore/absorb-main", sha="a1", changed_files=0)
    _run(db, _pr_job(7, 501, 44), gh)
    assert _change(db, "b1")["change_kind"] == "auto"
    assert _change(db, "a1")["change_kind"] == "auto"


def test_a_pull_request_whose_file_list_is_cut_reads_the_rest_of_its_paths(db, gh):
    gh.pull = _merged(number=45, base="dev", head="feat/g", sha="g1", paths=("src/widgets/a.py",),
                      paths_complete=False, changed_files=3)
    gh.pr_paths = ("src/widgets/a.py", "README.md", "src/widgets/b.py")
    _run(db, _pr_job(7, 501, 45), gh)
    assert gh.count("pull_request_paths") == 1
    assert db.execute("SELECT cardinality(paths) FROM changes WHERE repository_id = 501 AND sha = 'g1'"
                      ).fetchone() == (3,)


def test_a_merged_pull_request_without_a_merge_commit_writes_nothing_and_says_so(db, gh, capsys):
    gh.pull = _merged(number=46, base="dev", head="feat/f", sha=None)
    _run(db, _pr_job(7, 501, 46), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (0,)
    assert "no merge commit" in capsys.readouterr().out


def test_a_pull_request_github_does_not_list_as_merged_fails_the_job_and_is_no_later(db, gh):
    gh.pull = None
    with pytest.raises(WorkerError):  # a Later would not spend the attempt; the worker settles this one as failed
        _run(db, _pr_job(7, 501, 18), gh)


def test_a_direct_commit_is_held_pending_and_a_settle_is_queued_ten_minutes_out(db, gh):
    gh.assoc = {"c1": (), "c2": (P(12, True, "dev", "feat/a"),)}  # c2 belongs to a merged PR
    _run(db, _push_job(inst=7, repo_id=501, ref="refs/heads/dev", commits=["c1", "c2"], after="c2"), gh)
    assert _change(db, "c1")["state"] == "pending"
    assert _change(db, "c2") is None
    wait = db.execute("SELECT not_before - received_at FROM webhook_deliveries WHERE delivery_id = %s",
                      (diary_settle_id(7, 501, "c2"),)).fetchone()[0]
    assert timedelta(seconds=diary.PENDING_FOLD_S - 1) <= wait <= timedelta(seconds=diary.PENDING_FOLD_S + 1)


def test_the_pull_request_folds_the_commit_it_was_racing(db, gh, capsys):
    gh.assoc = {"c3": (P(13, False, "dev", "feat/c"),)}  # the PR is not merged yet: the race
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c3"], after="c3"), gh)
    assert _change(db, "c3")["state"] == "pending"
    capsys.readouterr()
    gh.pull = _merged(number=13, base="dev", head="feat/c", sha="m13")
    _run(db, _pr_job(7, 501, 13), gh)
    assert _change(db, "c3") is None
    assert _change(db, "m13")["kind"] == "pr"
    assert "diary pull request acme/widgets#13: change written, 1 racing commits folded" in capsys.readouterr().out


def test_a_pending_commit_with_still_no_pull_request_becomes_a_commit_change(db, gh):
    gh.assoc = {"c4": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c4"], after="c4"), gh)
    _age(db, "c4")
    _run(db, _settle_job(7, 501, after="c4"), gh)
    assert _change(db, "c4")["state"] == "final"
    assert _change(db, "c4")["kind"] == "commit"


def test_a_settle_takes_one_pass_of_rows_reads_the_stats_of_the_unread_and_queues_the_next_round(db, gh):
    shas = [f"k{i}" for i in range(diary.BACKFILL_CHUNK + 1)]
    _run(db, _push_job(7, 501, "refs/heads/dev", shas, after=shas[-1]), gh)
    for sha in shas:
        _age(db, sha)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501 AND files_changed IS NULL"
                      ).fetchone() == (1,)  # the push read the stats of the first pass and not of the last
    _run(db, _settle_job(7, 501, after=shas[-1]), gh)
    assert db.execute("SELECT state, count(*) FROM changes WHERE repository_id = 501 GROUP BY state "
                      "ORDER BY state").fetchall() == [("final", diary.BACKFILL_CHUNK), ("pending", 1)]
    nxt = diary_settle_id(7, 501, shas[-1], 1)
    assert _job(db, nxt)[:2] == ("diary_settle", "pending")
    assert db.execute("SELECT not_before FROM webhook_deliveries WHERE delivery_id = %s", (nxt,)).fetchone() == (None,)
    _run(db, _settle_job(7, 501, after=shas[-1], n=1), gh)
    assert db.execute("SELECT state, count(*) FROM changes WHERE repository_id = 501 AND files_changed IS NOT NULL "
                      "GROUP BY state ORDER BY state").fetchall() == [("final", diary.BACKFILL_CHUNK + 1)]
    assert _job(db, diary_settle_id(7, 501, shas[-1], 2)) is None


def test_a_settle_drops_a_commit_its_pull_request_claimed_meanwhile(db, gh):
    gh.assoc = {"c5": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c5"], after="c5"), gh)
    assert _change(db, "c5")["state"] == "pending"  # the control: there was a row to drop
    _age(db, "c5")
    gh.assoc = {"c5": (P(14, True, "dev", "feat/e"),)}
    _run(db, _settle_job(7, 501, after="c5"), gh)
    assert _change(db, "c5") is None


def test_a_push_after_its_pull_request_records_no_commit_change(db, gh):  # Review Focus 3
    gh.pull = _merged(number=15, base="dev", head="feat/d", sha="m15")
    _run(db, _pr_job(7, 501, 15), gh)
    gh.assoc = {s: (P(15, True, "dev", "feat/d"),) for s in ("f1", "f2", "m15")}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["f1", "f2", "m15"], after="m15"), gh)
    assert db.execute("SELECT kind, count(*) FROM changes WHERE repository_id = 501 GROUP BY kind"
                      ).fetchall() == [("pr", 1)]


def test_a_direct_commit_carried_by_a_release_is_still_a_change(db, gh):  # Review Focus 1
    gh.assoc = {"c9": (P(40, False, "main", "dev"),)}  # pushed to dev while the release PR is open
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c9"], after="c9", pushed_at=_BEFORE_MERGE), gh)
    assert db.execute("SELECT pending_pr FROM changes WHERE repository_id = 501 AND sha = 'c9'"
                      ).fetchone() == (None,)
    gh.pull = _merged(number=40, base="main", head="dev", sha="r40")
    _run(db, _pr_job(7, 501, 40), gh)
    gh.assoc = {"c9": (P(40, True, "main", "dev"),)}
    _age(db, "c9")
    _run(db, _settle_job(7, 501, after="c9"), gh)
    assert (_change(db, "c9")["kind"], _change(db, "c9")["state"]) == ("commit", "final")


def test_a_pushed_release_squash_is_never_a_commit_change(db, gh):  # Review Focus 1
    gh.pull = _merged(number=40, base="main", head="dev", sha="r40")
    _run(db, _pr_job(7, 501, 40), gh)
    gh.assoc = {"r40": (P(40, True, "main", "dev"),)}
    _run(db, _push_job(7, 501, "refs/heads/main", ["r40"], after="r40"), gh)  # the release PR's job came first
    gh.assoc = {}  # GitHub has not linked r41 to its release yet
    _run(db, _push_job(7, 501, "refs/heads/main", ["r41"], after="r41"), gh)  # the push came first: r41 waits
    gh.pull = _merged(number=41, base="main", head="dev", sha="r41")
    _run(db, _pr_job(7, 501, 41), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (0,)
    assert (_release(db, "r40"), _release(db, "r41")) == ((None, 40), (None, 41))


def test_a_rebase_merged_release_records_one_marker_and_no_commit_change(db, gh):  # Review Focus 1
    rel = P(47, True, "main", "dev")
    gh.assoc = {s: (rel,) for s in ("rb1", "rb2", "rb3")}  # dev's three commits, rebased onto main
    _run(db, _push_job(7, 501, "refs/heads/main", ["rb1", "rb2", "rb3"], after="rb3"), gh)
    gh.pull = _merged(number=47, base="main", head="dev", sha="rb3")
    _run(db, _pr_job(7, 501, 47), gh)
    gh.assoc = {}  # the next release, linked by GitHub only later
    _run(db, _push_job(7, 501, "refs/heads/main", ["rc1", "rc2"], after="rc2"), gh)
    _age(db, "rc1")
    _age(db, "rc2")
    gh.assoc = {s: (P(48, True, "main", "dev"),) for s in ("rc1", "rc2")}
    _run(db, _settle_job(7, 501, after="rc2"), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (0,)
    assert db.execute("SELECT sha, pr_number FROM releases WHERE repository_id = 501").fetchall() == [("rb3", 47)]


def test_a_release_squash_brought_to_dev_is_never_a_commit_change(db, gh, capsys):
    gh.pull = _merged(number=40, base="main", head="dev", sha="r40")
    _run(db, _pr_job(7, 501, 40), gh)
    gh.assoc = {"r40": (P(40, True, "main", "dev"),)}
    capsys.readouterr()
    _run(db, _push_job(7, 501, "refs/heads/dev", ["r40"], after="r40"), gh)  # dev fast-forwarded onto main
    assert _change(db, "r40") is None  # on dev a release owns nothing: the known sha decides
    assert "diary push acme/widgets@dev: 1 commits, 1 already recorded, 0 of merged pull requests, 0 pending" in (
        capsys.readouterr().out)  # the control: the push was read and the marker, not the link, is what skipped it


def test_an_absorb_push_records_no_second_release(db, gh, capsys):  # Review Focus 1
    rel, absorb = P(40, True, "main", "dev"), P(45, True, "dev", "chore/absorb-main-x")
    gh.assoc = {"s40": (rel,), "m1": (absorb,), "m2": (absorb,)}  # s40: main's release squash, no marker yet
    gh.parents = {"m2": 2}  # the head is the absorb's merge commit
    _run(db, _push_job(7, 501, "refs/heads/dev", ["s40", "m1", "m2"], after="m2"), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (0,)
    assert "1 commits, 0 already recorded, 1 of merged pull requests, 0 pending" in capsys.readouterr().out


def test_a_merge_pushed_without_a_pull_request_is_one_commit_change(db, gh):
    gh.assoc = {"x1": (), "x2": ()}
    gh.parents = {"x2": 2}  # main merged into dev locally, then pushed
    _run(db, _push_job(7, 501, "refs/heads/dev", ["x1", "x2"], after="x2"), gh)
    assert _change(db, "x1") is None
    assert _change(db, "x2")["state"] == "pending"


def test_the_author_is_the_linked_login_else_the_pusher(db, gh):
    gh.assoc = {"c6": (), "c7": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c6", "c7"], after="c7", usernames=["ana", None],
                       pusher="mert"), gh)
    assert (_change(db, "c6")["author_login"], _change(db, "c7")["author_login"]) == ("ana", "mert")


def test_a_commit_change_keeps_the_subject_line_and_never_the_message_body(db, gh):
    body = "Fix the widget\n\nThe long account of why, which is somebody's prose and no part of a diary."
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c10"], after="c10", messages={"c10": body}), gh)
    assert db.execute("SELECT title FROM changes WHERE repository_id = 501 AND sha = 'c10'"
                      ).fetchone() == ("Fix the widget",)


def test_a_push_at_githubs_commit_cap_records_what_it_carries_and_says_it_was_cut(db, gh, capsys):
    shas = [f"k{i}" for i in range(diary_jobs.PUSH_COMMITS_LISTED)]
    _run(db, _push_job(7, 501, "refs/heads/dev", shas, after=shas[-1]), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (len(shas),)
    assert gh.count("commit_stats") == diary.BACKFILL_CHUNK  # the rest are read by the settle, one pass at a time
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501 AND files_changed IS NULL"
                      ).fetchone() == (len(shas) - diary.BACKFILL_CHUNK,)
    said = capsys.readouterr().out
    assert f"payload cut at {diary_jobs.PUSH_COMMITS_LISTED} commits, older commits of this push not recorded" in said


def test_a_push_under_the_cap_does_not_say_it_was_cut(db, gh, capsys):
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c11"], after="c11"), gh)
    said = capsys.readouterr().out
    assert "diary push acme/widgets@dev: 1 commits" in said  # the control: the line is printed at all
    assert "payload cut" not in said


def test_a_push_to_a_branch_nobody_tracks_records_nothing_and_says_so(db, gh, capsys):
    _run(db, _push_job(7, 501, "refs/heads/feat/z", ["c12"], after="c12"), gh)
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id = 501").fetchone() == (0,)
    assert "feat/z" in capsys.readouterr().out
    assert gh.calls == []


def test_a_forced_push_is_recorded_like_any_other(db, gh):
    delivery = _push_job(7, 501, "refs/heads/dev", ["c13"], after="c13")
    forced = json.loads(delivery.body)
    forced["forced"] = True
    _run(db, replace(delivery, body=json.dumps(forced).encode()), gh)
    assert _change(db, "c13")["state"] == "pending"


def test_a_reinstalled_repository_s_rows_follow_it_to_the_installation_that_now_holds_it(db, gh):
    _status(db, 6, "allowed")
    diary_store.write_change(db, _earlier_row(installation_id=6, sha="old1"))
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c14"], after="c14"), gh)
    assert db.execute("SELECT installation_id FROM changes WHERE repository_id = 501 AND sha = 'old1'"
                      ).fetchone() == (7,)


def _earlier_row(*, installation_id: int, sha: str) -> diary_store.Change:
    return diary_store.Change(
        installation_id=installation_id, repository_id=501, repo="acme/widgets", sha=sha, branch="dev",
        kind="commit", state="final", source="live", pr_number=None, pending_pr=None, title="earlier",
        author_login="ana", author_name=None, author_is_bot=False, merged_by_login=None,
        occurred_at=datetime(2026, 10, 1, tzinfo=timezone.utc), utc_offset=None, files_changed=1, additions=1,
        deletions=1, paths=("src/widgets/a.py",), change_kind="other", review_id=None)


def test_a_tag_push_writes_a_release_and_a_deleted_tag_removes_it(db, gh):
    gh.on_branch = {"r9": {"main"}}
    _run(db, _push_job(7, 501, "refs/tags/v0.107", [], after="t1", head="r9"), gh)
    assert _release(db, "r9") == ("v0.107", None)
    assert db.execute("SELECT released_at FROM releases WHERE repository_id = 501 AND sha = 'r9'"
                      ).fetchone() == (_HEAD_TIME,)
    _run(db, _push_job(7, 501, "refs/tags/v0.107", [], after="0" * 40, deleted=True), gh)
    assert _release(db, "r9") is None


def test_a_tag_is_a_release_only_when_its_commit_is_on_a_tracked_branch(db, gh):
    _run(db, _push_job(7, 501, "refs/tags/s1-before-rebase", [], after="t2", head="s1"), gh)
    assert _release(db, "s1") is None
    assert gh.count("commit_on_branch") == 2  # the default, then the diary branch
    gh.pull = _merged(number=40, base="main", head="dev", sha="r40")
    _run(db, _pr_job(7, 501, 40), gh)
    _run(db, _push_job(7, 501, "refs/tags/v0.108", [], after="t3", head="r40"), gh)
    assert _release(db, "r40") == ("v0.108", 40)
    assert gh.count("commit_on_branch") == 2  # a known sha: no compare


def test_a_tag_pushed_before_its_branch_does_not_hide_the_tagged_commit(db, gh):
    gh.on_branch = {"d1": {"main"}}
    gh.assoc = {"d1": ()}  # `git push --follow-tags`: the tag's event first
    _run(db, _push_job(7, 501, "refs/tags/v2", [], after="t4", head="d1"), gh)
    _run(db, _push_job(7, 501, "refs/heads/main", ["d1"], after="d1"), gh)
    _age(db, "d1")
    _run(db, _settle_job(7, 501, after="d1"), gh)
    assert (_change(db, "d1")["kind"], _change(db, "d1")["state"]) == ("commit", "final")
    assert _release(db, "d1") == ("v2", None)  # the marker stays


def test_a_blocked_installation_s_job_records_nothing_and_says_it_was_blocked(db, gh, capsys):
    _status(db, 7, "blocked")
    gh.assoc = {"c8": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c8"], after="c8"), gh)
    assert _change(db, "c8") is None
    assert gh.calls == []
    assert "installation 7 is blocked, nothing recorded" in capsys.readouterr().out  # the control: the job ran


def test_an_uninstalled_installation_s_job_calls_nothing(db, gh):
    _uninstalled(db, 7)
    minted = []
    diary_jobs.run(db, _pr_job(7, 501, 16), token_for=lambda i: minted.append(i) or "t", gh=gh)
    assert minted == []
    assert gh.calls == []


def test_a_rate_limit_becomes_a_later_with_github_s_wait(db, gh):
    gh.raise_on("merged_pull_request", github.RateLimited("r", status=403, retry_after_s=37))
    with pytest.raises(queue.Later) as e:
        _run(db, _pr_job(7, 501, 17), gh)
    assert e.value.outcome.wait_s == 37
    gh.raise_on("merged_pull_request", github.RateLimited("r", status=200, retry_after_s=None))
    with pytest.raises(queue.Later) as e:
        _run(db, _pr_job(7, 501, 17), gh)
    assert e.value.outcome.wait_s == diary.RATE_LIMIT_FALLBACK_S


def test_the_diary_branch_is_derived_once_a_day(db, gh):
    gh.pulls_by_base = {"dev": 239, "main": 69}

    def derive():
        return ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets",
                               default_branch="main", token="t", gh=gh)

    assert derive().diary == "dev"
    once = gh.count("merged_pull_bases")
    assert once > 1  # it followed the pages, a hundred at a time
    assert gh.count("merged_pull_requests") == 0  # the slim count, never the listing that reads every file
    derive()
    assert gh.count("merged_pull_bases") == once  # fresh for BRANCH_TTL_S
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    derive()
    assert gh.count("merged_pull_bases") == 2 * once


def test_a_branch_count_stops_at_branch_pages_and_says_it_was_cut(db, gh, capsys):
    gh.pulls_page = _pulls(100, base="dev"), "MORE"  # GitHub always has another page
    ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch="main",
                    token="t", gh=gh)
    assert gh.count("merged_pull_bases") == diary.BRANCH_PAGES
    assert f"count cut at {diary.BRANCH_PAGES} pages" in capsys.readouterr().out


def test_a_changed_default_branch_derives_again_before_the_day_is_up(db, gh):
    gh.pulls_by_base = {"dev": 3}
    for default in ("main", "trunk"):
        ensure_branches(db, installation_id=7, repository_id=501, repo="acme/widgets", default_branch=default,
                        token="t", gh=gh)
    assert gh.count("merged_pull_bases") == 2
    assert diary_store.stored_branches(db, 501).default == "trunk"


def test_a_re_derivation_github_fails_keeps_the_stored_pair_and_the_job_still_writes(db, gh, capsys):
    _seed(db)  # main/dev
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    before = diary_store.stored_branches(db, 501)
    gh.raise_on("merged_pull_bases", github.GitHubError("POST /graphql failed (502)", status=502))
    gh.assoc = {"c40": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c40"], after="c40"), gh)
    assert _change(db, "c40")["state"] == "pending"  # the job wrote
    assert gh.count("merged_pull_bases") == 1  # the control: the derivation was asked for and failed
    assert diary_store.stored_branches(db, 501) == before  # nothing was stored over the pair
    assert "diary branches acme/widgets: derivation failed (GitHubError), keeping dev/main" in capsys.readouterr().out


def test_a_re_derivation_that_times_out_keeps_the_stored_pair_too(db, gh, capsys):
    """`github.request` wraps only HTTP and URL errors, so a timeout or a reset connection reaches the derivation as
    the `OSError` it is; it is the same "GitHub did not answer" and keeps the pair the same way."""
    _seed(db)  # main/dev
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    gh.raise_on("merged_pull_bases", TimeoutError("timed out"))
    gh.assoc = {"c41": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c41"], after="c41"), gh)
    assert _change(db, "c41")["state"] == "pending"
    assert gh.count("merged_pull_bases") == 1
    assert "diary branches acme/widgets: derivation failed (TimeoutError), keeping dev/main" in capsys.readouterr().out


def test_a_failed_re_derivation_after_a_rename_takes_the_default_its_payload_names(db, gh):
    """The default branch is GitHub's fact and the payload carries it; only the diary branch is derived. So a failed
    derivation keeps the stored diary branch and works on the default it was told, which is tracked."""
    _seed(db)  # main/dev
    gh.raise_on("merged_pull_bases", github.GitHubError("POST /graphql failed (502)", status=502))
    gh.assoc = {"c42": ()}
    _run(db, _push_job(7, 501, "refs/heads/trunk", ["c42"], after="c42", default_branch="trunk"), gh)
    assert _change(db, "c42")["state"] == "pending"
    assert diary_store.stored_branches(db, 501).default == "main"  # nothing stored: the next job derives again


def test_a_first_derivation_github_fails_fails_the_job(db, gh):
    _status(db, 7, "allowed")
    db.execute("DELETE FROM diary_branches WHERE repository_id = 501")
    gh.raise_on("merged_pull_bases", github.GitHubError("POST /graphql failed (502)", status=502))
    gh.assoc = {"c41": ()}
    with pytest.raises(github.GitHubError):
        diary_jobs.run(db, _push_job(7, 501, "refs/heads/dev", ["c41"], after="c41"), token_for=lambda i: "t", gh=gh)
    assert _change(db, "c41") is None
    assert gh.count("merged_pull_bases") == 1  # the control: it was the derivation that failed


def test_a_rate_limit_during_a_re_derivation_is_still_a_wait(db, gh):
    _seed(db)
    _age_branches(db, 501, seconds=diary.BRANCH_TTL_S + 1)
    gh.raise_on("merged_pull_bases", github.RateLimited("r", status=403, retry_after_s=41))
    gh.assoc = {"c43": ()}
    with pytest.raises(queue.Later) as e:
        _run(db, _push_job(7, 501, "refs/heads/dev", ["c43"], after="c43"), gh)
    assert e.value.outcome.wait_s == 41
    assert _change(db, "c43") is None


def test_a_diary_kind_nobody_handles_fails_loudly_and_every_diary_kind_is_handled(db, gh):
    with pytest.raises(WorkerError, match="diary_unknown"):
        _run(db, _delivery("diary_unknown"), gh)
    assert gh.calls == []
    assert set(diary_jobs._HANDLED) == set(DIARY_KINDS)


def test_a_release_squash_pushed_to_dev_before_its_pull_request_job_is_not_a_commit_change(db, gh):
    gh.assoc = {"r40": ()}  # GitHub has not linked the squash to its release yet
    _run(db, _push_job(7, 501, "refs/heads/dev", ["r40"], after="r40", pushed_at=_AFTER_MERGE), gh)
    assert _change(db, "r40")["state"] == "pending"  # the control: the push came first and wrote a row
    gh.pull = _merged(number=40, base="main", head="dev", sha="r40")
    _run(db, _pr_job(7, 501, 40), gh)
    assert _change(db, "r40") is None
    assert _release(db, "r40") == (None, 40)


@pytest.mark.parametrize("tagged", [False, True])
def test_a_direct_dev_commit_a_release_merged_over_is_a_change_whichever_job_ran_first(db, gh, tagged):
    if tagged:
        # A tag on the commit, dated before the push: the marker's `released_at` is then earlier than the push, and
        # only the release pull request's own merge time says the commit was there before the release.
        gh.on_branch = {"c9": {"main"}}
        _run(db, _push_job(7, 501, "refs/tags/v9", [], after="t9", head="c9",
                           head_timestamp=(_BEFORE_MERGE - timedelta(hours=1)).isoformat()), gh)
    gh.pull = _merged(number=40, base="main", head="dev", sha="c9")  # the release PR's job came first
    _run(db, _pr_job(7, 501, 40), gh)
    assert _release(db, "c9")[1] == 40
    gh.assoc = {"c9": (P(40, True, "main", "dev"),)}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c9"], after="c9", pushed_at=_BEFORE_MERGE), gh)  # the delayed push
    assert _change(db, "c9")["state"] == "pending"
    _age(db, "c9")
    _run(db, _settle_job(7, 501, after="c9"), gh)
    assert (_change(db, "c9")["kind"], _change(db, "c9")["state"]) == ("commit", "final")
    assert _release(db, "c9")[1] == 40


def test_a_merge_commit_that_is_not_the_head_does_not_make_the_push_a_merge(db, gh):
    gh.parents = {"x2": 2}  # the head has one parent: the push is a fast-forward, commit by commit
    _run(db, _push_job(7, 501, "refs/heads/dev", ["x1", "x2", "x3"], after="x3"), gh)
    assert all(_change(db, sha)["state"] == "pending" for sha in ("x1", "x2", "x3"))


def test_a_head_whose_parent_count_github_did_not_state_is_not_a_merge(db, gh):
    gh.parents = {"y2": None}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["y1", "y2"], after="y2"), gh)
    assert all(_change(db, sha)["state"] == "pending" for sha in ("y1", "y2"))


@pytest.mark.parametrize("paths,files,kind", [(("README.md",), 1, "docs"), ((), 0, "auto")])
def test_a_commit_past_the_first_pass_gets_its_kind_from_the_stats_the_settle_reads(db, gh, paths, files, kind):
    gh.stats = github.CommitStats(files, files, files, paths)
    shas = [f"q{i}" for i in range(diary.BACKFILL_CHUNK + 1)]
    _run(db, _push_job(7, 501, "refs/heads/dev", shas, after=shas[-1]), gh)
    assert _change(db, shas[-1])["change_kind"] == "other"  # the control: no stats, no paths, a subject with no prefix
    assert _change(db, shas[0])["change_kind"] == kind
    for sha in shas:
        _age(db, sha)
    _run(db, _settle_job(7, 501, after=shas[-1]), gh)
    _run(db, _settle_job(7, 501, after=shas[-1], n=1), gh)
    assert _change(db, shas[-1])["change_kind"] == kind


def test_a_settle_queued_before_a_rename_of_the_default_branch_does_not_flip_the_stored_one_back(db, gh):
    gh.assoc = {"c15": ()}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["c15"], after="c15"), gh)  # seeds main/dev
    _age(db, "c15")
    _run(db, _settle_job(7, 501, after="c15", default_branch="master"), gh)
    assert _change(db, "c15")["state"] == "final"  # the control: the settle ran
    assert diary_store.stored_branches(db, 501).default == "main"
    assert gh.count("merged_pull_bases") == 0


def test_a_push_line_adds_up_its_commits(db, gh, capsys):
    diary_store.write_change(db, _earlier_row(installation_id=7, sha="k1"))
    gh.assoc = {"o1": (P(12, True, "dev", "feat/a"),)}
    _run(db, _push_job(7, 501, "refs/heads/dev", ["k1", "o1", "p1"], after="p1"), gh)
    assert ("diary push acme/widgets@dev: 3 commits, 1 already recorded, 1 of merged pull requests, 1 pending"
            in capsys.readouterr().out)


def test_a_write_the_dedup_refused_is_counted_and_queues_no_settle(db, gh, monkeypatch, capsys):
    monkeypatch.setattr(diary_store, "write_change", lambda conn, change: False)
    _run(db, _push_job(7, 501, "refs/heads/dev", ["w1"], after="w1"), gh)
    said = capsys.readouterr().out
    assert "1 commits, 0 already recorded, 0 of merged pull requests, 0 pending, 1 refused by the dedup" in said
    assert _job(db, diary_settle_id(7, 501, "w1")) is None


def test_a_push_whose_settle_is_already_queued_says_so(db, gh, capsys):
    _run(db, _push_job(7, 501, "refs/heads/dev", ["a1"], after="z1"), gh)
    assert "settle already queued" not in capsys.readouterr().out  # the control: the first one was queued
    _run(db, _push_job(7, 501, "refs/heads/dev", ["a2"], after="z1"), gh)  # another push event, the same head
    assert "1 pending, settle already queued" in capsys.readouterr().out


def test_a_diary_job_does_not_need_a_provider_key_for_its_token(db, monkeypatch):
    for name in ("GOOGLE_API_KEY", "OPENROUTER_API_KEY", "TYPESAFE_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(handler, "_STATE", {})
    settings = Settings(database_url="postgresql:///x", webhook_secret="w", app_id="1",
                        reader_model="claude-sonnet-5-5")
    monkeypatch.setattr("diffox.service.settings.load", lambda: settings)
    monkeypatch.setattr("diffox.service.appjwt.TokenCache",
                        lambda settings, *, request=None, margin_s=None: _CacheOf("minted"))
    with pytest.raises(handler.MissingProviderKey):
        handler._deps()  # the control: in this environment a review's gate would refuse
    handler._STATE.clear()
    minted = []
    monkeypatch.setattr(handler.diary_jobs, "run",
                        lambda conn, d, *, token_for, **kw: minted.append(token_for(7)))
    handler.review_delivery(db, _delivery(KIND_DIARY_PUSH))
    assert minted == ["minted"]


class _CacheOf:
    """A token cache whose every installation answers one token."""

    def __init__(self, token):
        self._token = token

    def get(self, installation_id):
        return type("Minted", (), {"token": self._token})()


def test_the_worker_hands_diary_kinds_to_the_diary_and_never_to_review(monkeypatch, db):
    seen = []
    # THE WORKER'S OWN SETTINGS AND TOKENS, as `_token_cache()` leaves them.
    monkeypatch.setattr(handler, "_STATE", {"settings": Settings(database_url="postgresql:///x", webhook_secret="w",
                                                                 app_id="1", reader_model="claude-sonnet-5-5"),
                                            "tokens": _CacheOf("t")})
    summarisers = {}
    monkeypatch.setattr(handler.diary_jobs, "run",
                        lambda conn, d, *, summariser, **kw: (seen.append(d.kind), summarisers.update({d.kind: summariser})))
    monkeypatch.setattr(handler, "review", lambda *a, **k: pytest.fail("a diary job reached review()"))
    monkeypatch.setattr(handler, "_summariser", lambda: "the summary seat")  # the control: only the summary kind asks for it
    for kind in DIARY_KINDS:
        handler.review_delivery(db, _delivery(kind))
    assert seen == list(DIARY_KINDS)
    assert summarisers == {kind: ("the summary seat" if kind == KIND_DIARY_SUMMARY else None) for kind in DIARY_KINDS}
