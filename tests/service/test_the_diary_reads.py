"""The diary's reads, against a real Postgres and a history-shaped artifact: scoped to what the viewer reaches, final rows
only, and every review figure the pull request's own.

The data is `diary_made_up_changes.json` (made up, shaped after two real histories) through the recorder's writers
(`diary_seed`). Nothing is mocked.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg", reason="the `service` extra is not installed")

from diffox.comment.badges import BLOCKING, MINOR  # noqa: E402 - after the importorskip, on purpose
from diffox.comment.badges import stored_severities  # noqa: E402
from diffox.service import diary, diary_analysis, diary_store, metrics, posted, records  # noqa: E402
from diffox.service.diary_access import Repo, Visible  # noqa: E402
from diffox.service import diary_views  # noqa: E402
from diffox.service.diary_views import (  # noqa: E402
    Release,
    coverage,
    missing_backfills,
    read_change,
    read_releases,
    read_rows,
    release_of,
    review_facts,
    scope_of,
)
from tests.service import diary_seed  # noqa: E402

IID = 91001
OTHER = IID + 1
WEB, API = 8101, 8102
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
AGO = NOW - timedelta(days=diary.BACKFILL_DAYS)
FUTURE = NOW + timedelta(days=1)
WORLD = [(WEB, "acme/web"), (API, "acme/api")]
_BLOCKING = stored_severities(BLOCKING)[0]
_MINOR = stored_severities(MINOR)[0]


def visible(*ids) -> Visible:
    repos = tuple(Repo(rid, name, "main") for rid, name in WORLD if rid in ids)
    return Visible(frozenset(r.id for r in repos), False, repos)


def _installation(db, iid=IID) -> None:
    db.execute("INSERT INTO installations (installation_id, account_login, status) VALUES (%s, %s, 'allowed') "
               "ON CONFLICT DO NOTHING", (iid, f"acct{iid}"))


def _review(db, rid: str, repo: str, pr: int, *, iid: int = IID) -> None:
    _installation(db, iid)
    db.execute("INSERT INTO reviews (review_id, installation_id, repo, pr, head_sha, funnel, dollars, seconds, completed, "
               " charged_usd, price_version, created_at) VALUES (%s, %s, %s, %s, %s, '{}'::jsonb, 0.05, 60, true, "
               " 0.40, '2026-09d/normal', now())", (rid, iid, repo, pr, "sha-" + rid))


def _finding(db, rid: str, fp: str, *, severity: str = _BLOCKING, at_merge="unchanged", published=True,
             held_by=None) -> None:
    db.execute("INSERT INTO findings (review_id, fingerprint, file, line, severity, lens, published, at_merge, held_by) "
               "VALUES (%s, %s, 'src/a.py', 5, %s, 'correctness', %s, %s, %s)",
               (rid, fp, severity, published, at_merge, held_by))


def _seed(db, *, reviews=(), repos=WORLD, iid=IID):
    return diary_seed.seed(db, installation_id=iid, repos=repos, now=NOW, reviews=reviews)


def _humans(db, repo: str, n: int) -> list:
    """The n newest non-automatic PR numbers of the repository, in the order the seed would review them."""
    got = db.execute("SELECT pr_number FROM changes WHERE repo = %s AND change_kind <> 'auto' "
                     "ORDER BY occurred_at DESC LIMIT %s", (repo, n)).fetchall()
    assert len(got) == n
    return [r[0] for r in got]


def _cur(days=30) -> diary_analysis.Period:
    return diary_analysis.periods(NOW, days, 0)[0]


# --- the fixture -------------------------------------------------------------------------------------------------


def test_the_seed_is_written_by_the_recorder_s_own_writer(db):
    facts = _seed(db)
    assert db.execute("SELECT count(*) FROM changes WHERE installation_id=%s", (IID,)).fetchone()[0] \
        == sum(len(s) for s in facts.shas.values()) > 0
    areas, paths = db.execute("SELECT areas, paths FROM changes WHERE installation_id=%s ORDER BY occurred_at DESC LIMIT 1",
                              (IID,)).fetchone()
    assert tuple(areas) == diary.areas_of(paths) and paths
    # the JSON alone answers what the database holds, newest first
    assert diary_seed.facts(WORLD, NOW) == facts
    for rid, name in WORLD:
        stored = db.execute("SELECT sha, title FROM changes WHERE repository_id=%s ORDER BY occurred_at DESC, change_id DESC",
                            (rid,)).fetchall()
        assert tuple(s for s, _t in stored) == facts.shas[name] and tuple(t for _s, t in stored) == facts.titles[name]
    # the artifact's shape: bots among the authors, classified, and a release marker made of one of its merge commits
    kinds = {k for (k,) in db.execute("SELECT DISTINCT change_kind FROM changes WHERE installation_id=%s", (IID,))}
    assert {"auto", "feat", "fix"} <= kinds
    tagged = db.execute("SELECT count(*) FROM releases r JOIN changes c ON c.repository_id=r.repository_id AND c.sha=r.sha "
                        "WHERE r.installation_id=%s AND r.released_at = c.occurred_at + interval '1 minute'", (IID,)).fetchone()[0]
    assert tagged == db.execute("SELECT count(*) FROM releases WHERE installation_id=%s", (IID,)).fetchone()[0] > 0
    assert db.execute("SELECT count(*) FROM diary_backfills WHERE installation_id=%s AND state='done'", (IID,)).fetchone()[0] == 2


def test_the_seed_drops_what_is_older_than_the_backfill_and_the_releases_made_of_it(monkeypatch):
    whole = diary_seed.facts(WORLD, NOW)
    assert (len(whole.shas["acme/web"]), len(whole.shas["acme/api"])) == (150, 100), "FLOOR: nothing is dropped at 90 days"
    monkeypatch.setattr(diary, "BACKFILL_DAYS", 30)
    short = diary_seed.facts(WORLD, NOW)
    assert len(short.shas["acme/web"]) == 150 and 0 < len(short.shas["acme/api"]) < 100
    assert short.shas["acme/api"] == whole.shas["acme/api"][:len(short.shas["acme/api"])], "the newest are the ones kept"
    plan = diary_seed._plan(WORLD, NOW)
    kept = {p.sha for p in plan["acme/api"][0]}
    assert plan["acme/api"][1] and {t.sha for t in plan["acme/api"][1]} <= kept
    assert len(diary_seed._plan(WORLD, NOW)["acme/api"][1]) < 10, "releases made of dropped pull requests are dropped too"
    assert all(p.occurred_at >= NOW - timedelta(days=30) for p in plan["acme/api"][0])


def test_the_seed_refuses_what_the_fixture_cannot_give(db):
    with pytest.raises(ValueError):
        diary_seed.seed(db, installation_id=IID, repos=[(1, "a/a"), (2, "b/b"), (3, "c/c")], now=NOW)
    with pytest.raises(ValueError):
        diary_seed.seed(db, installation_id=IID, repos=WORLD, now=datetime(2026, 10, 31, 12, 0))
    with pytest.raises(ValueError):
        diary_seed.seed(db, installation_id=IID, repos=WORLD, now=NOW, reviews=[("acme/none", 1)])
    with pytest.raises(LookupError):  # a review the database does not hold is not silently skipped
        diary_seed.seed(db, installation_id=IID, repos=WORLD, now=NOW, reviews=[("acme/api", 1)])


# --- scope -------------------------------------------------------------------------------------------------------


def test_a_read_returns_only_the_scoped_repositories(db):          # control: both in scope, both come back
    _seed(db)
    both, cut = read_rows(db, IID, scope_of(visible(WEB, API), ""), since=AGO, until=FUTURE)
    assert {r.repository_id for r in both} == {WEB, API} and not cut
    rows, cut = read_rows(db, IID, scope_of(visible(WEB), ""), since=AGO, until=FUTURE)
    assert rows and {r.repository_id for r in rows} == {WEB} and not cut
    assert {r.repo for r in rows} == {"acme/web"}


def test_a_read_is_newest_first_and_names_the_repository_as_it_is_called_now(db):
    _seed(db)
    db.execute("UPDATE changes SET repo = 'old/name' WHERE repository_id = %s", (WEB,))
    rows, _cut = read_rows(db, IID, scope_of(visible(WEB), ""), since=AGO, until=FUTURE)
    assert {r.repo for r in rows} == {"acme/web"}, "the visible list's name, not the stored one"
    assert [r.occurred_at for r in rows] == sorted((r.occurred_at for r in rows), reverse=True)
    assert rows[0].occurred_at == NOW - timedelta(hours=1)


def test_an_invisible_name_and_an_unknown_one_scope_alike():
    web = visible(WEB)
    hidden, unknown = scope_of(web, "acme/api"), scope_of(web, "nope/nope")
    assert hidden == unknown and hidden.dropped and hidden.one is None and hidden.ids == (WEB,)
    named = scope_of(web, "ACME/Web")                       # control: a visible name, in any case, is that repository
    assert named.one == Repo(WEB, "acme/web", "main") and not named.dropped and named.names == ("acme/web",)
    assert scope_of(web, "") == scope_of(web, "  ") == scope_of(web, None) and not scope_of(web, "").dropped
    assert "api" not in repr(hidden), "the scope never holds the asked text"


def test_a_scope_over_an_empty_list_reads_nothing(db):
    _seed(db)
    nothing = scope_of(visible(), "")
    assert read_rows(db, IID, nothing, since=AGO, until=FUTURE) == ([], False)
    assert read_releases(db, IID, nothing, since=AGO, until=FUTURE) == []
    assert coverage(db, IID, nothing).since is None and missing_backfills(db, IID, nothing) == ()
    cur = _cur()
    zero = review_facts(db, IID, nothing, cur=cur, prev=None)
    assert zero.critical == () and zero.judged == 0 and zero.addressed == 0     # zeros, which the page prints as "—"
    assert read_change(db, IID, nothing, "a" * 40) is None
    full = read_rows(db, IID, scope_of(visible(WEB), ""), since=AGO, until=FUTURE)[0]
    assert full and read_change(db, IID, nothing, full[0].sha) is None           # control: the same sha, a scope that reaches
    assert read_change(db, IID, scope_of(visible(WEB), ""), full[0].sha) is not None


def test_pending_rows_are_not_read(db):
    _seed(db)
    scope = scope_of(visible(WEB), "")
    before = len(read_rows(db, IID, scope, since=AGO, until=FUTURE)[0])
    pending = diary_store.Change(
        installation_id=IID, repository_id=WEB, repo="acme/web", sha="p" * 40, branch="main", kind="commit",
        state="pending", source="live", pr_number=None, pending_pr=None, title="waits", author_login="ada",
        author_name="Ada", author_is_bot=False, merged_by_login=None, occurred_at=NOW - timedelta(minutes=5),
        utc_offset=None, files_changed=1, additions=1, deletions=0, paths=("src/x.py",), change_kind="feat",
        review_id=None)
    assert diary_store.write_change(db, pending)
    assert len(read_rows(db, IID, scope, since=AGO, until=FUTURE)[0]) == before
    assert read_change(db, IID, scope, "p" * 40) is None
    diary_store.finalize_pending(db, WEB, ["p" * 40])      # control: once final, the same row is read
    rows = read_rows(db, IID, scope, since=AGO, until=FUTURE)[0]
    assert len(rows) == before + 1 and rows[0].sha == "p" * 40
    assert read_change(db, IID, scope, "p" * 40) is not None


def test_a_read_past_its_bound_says_it_was_cut(db):
    facts = _seed(db)
    scope = scope_of(visible(WEB), "")
    total = len(facts.shas["acme/web"])
    assert total > 3
    rows, cut = read_rows(db, IID, scope, since=AGO, until=FUTURE, most=3)
    assert len(rows) == 3 and cut is True
    assert [r.sha for r in rows] == list(facts.shas["acme/web"][:3]), "the newest are kept"
    rows, cut = read_rows(db, IID, scope, since=AGO, until=FUTURE, most=total)     # control: exactly the bound is not cut
    assert len(rows) == total and cut is False


def test_a_read_is_bounded_by_its_period_half_open(db):
    facts = _seed(db)
    scope = scope_of(visible(WEB), "")
    rows, _ = read_rows(db, IID, scope, since=AGO, until=FUTURE)
    mid = rows[10].occurred_at
    inside, _ = read_rows(db, IID, scope, since=mid, until=FUTURE)
    assert inside[-1].occurred_at == mid, "since is inclusive"
    outside, _ = read_rows(db, IID, scope, since=AGO, until=mid)
    assert all(r.occurred_at < mid for r in outside) and len(inside) + len(outside) >= len(rows)
    assert len(facts.shas["acme/web"]) == len(rows)


def test_one_change_is_read_within_its_scope_only(db):
    facts = _seed(db)
    sha = facts.shas["acme/api"][0]
    got = read_change(db, IID, scope_of(visible(WEB, API), ""), sha)
    assert got is not None and got.repo == "acme/api" and got.sha == sha
    assert read_change(db, IID, scope_of(visible(WEB), ""), sha) is None, "an invisible repository's change is not found"
    assert read_change(db, IID, scope_of(visible(WEB, API), "acme/web"), sha) is None, "nor one outside ?repo="
    assert read_change(db, IID + 1, scope_of(visible(WEB, API), ""), sha) is None, "nor another installation's"
    # one sha in two repositories (a fork carries its parent's history): the newest match, and each scope its own
    db.execute("UPDATE changes SET sha = %s WHERE repository_id = %s AND sha = %s", (sha, WEB, facts.shas["acme/web"][5]))
    both = read_change(db, IID, scope_of(visible(WEB, API), ""), sha)
    times = dict(db.execute("SELECT repository_id, occurred_at FROM changes WHERE sha = %s", (sha,)).fetchall())
    assert set(times) == {WEB, API} and times[WEB] != times[API], "FLOOR: two matches, told apart by time"
    assert both.occurred_at == max(times.values()) and both.repository_id == max(times, key=times.get)
    assert read_change(db, IID, scope_of(visible(WEB, API), "acme/web"), sha).repository_id == WEB
    assert read_change(db, IID, scope_of(visible(WEB, API), "acme/api"), sha).repository_id == API


def test_releases_are_scoped_and_bounded(db):
    _seed(db)
    both = read_releases(db, IID, scope_of(visible(WEB, API), ""), since=AGO, until=FUTURE)
    assert {r.repository_id for r in both} == {WEB, API} and all(isinstance(r, Release) and r.tag for r in both)
    assert [r.released_at for r in both] == sorted((r.released_at for r in both), reverse=True)
    only = read_releases(db, IID, scope_of(visible(WEB), ""), since=AGO, until=FUTURE)
    assert only and {r.repository_id for r in only} == {WEB} and len(only) < len(both)
    cutoff = only[3].released_at
    later = read_releases(db, IID, scope_of(visible(WEB), ""), since=cutoff, until=FUTURE)
    assert later[-1].released_at == cutoff and len(later) == 4
    assert read_releases(db, IID, scope_of(visible(WEB), ""), since=AGO, until=cutoff)[0].released_at < cutoff


def test_release_of_is_the_first_release_at_or_after_the_change(db):
    _seed(db)
    scope = scope_of(visible(WEB, API), "")
    marks = sorted(read_releases(db, IID, scope, since=AGO, until=FUTURE), key=lambda r: r.released_at)
    mark = next(m for m in marks if m.repository_id == WEB)
    after = [m for m in marks if m.repository_id == WEB and m.released_at > mark.released_at][0]
    change = read_change(db, IID, scope, mark.sha)       # the change the release was cut from: a minute BEFORE its release
    assert change.occurred_at == mark.released_at - timedelta(minutes=1)
    assert release_of(db, IID, change) == mark
    later = replace(change, occurred_at=mark.released_at + timedelta(minutes=1))   # a minute AFTER: the next release carries it
    assert release_of(db, IID, later) == after
    exactly = replace(change, occurred_at=mark.released_at)                        # at the instant: that release (>=)
    assert release_of(db, IID, exactly) == mark
    last = max(m.released_at for m in marks if m.repository_id == WEB)
    assert release_of(db, IID, replace(change, occurred_at=last + timedelta(minutes=1))) is None, "not released yet"
    other = replace(change, repository_id=API)
    assert release_of(db, IID, other).repository_id == API, "a release of another repository never carries it"


# --- review facts ------------------------------------------------------------------------------------------------


def test_a_seeded_change_can_carry_a_review(db):
    _review(db, "rv-a", "acme/api", 9001)
    _review(db, "rv-b", "acme/api", 9002)
    _finding(db, "rv-a", "a1")                                            # shown
    _finding(db, "rv-a", "a2", published=False)                           # held back: never shown
    _finding(db, "rv-a", "a3", held_by=records.DECLINED)                  # published but kept off the pull request
    _finding(db, "rv-b", "b1")
    _finding(db, "rv-b", "b2", severity=_MINOR)
    facts = _seed(db, reviews=[("acme/api", 9001), ("acme/api", 9002)])
    stored = dict(db.execute("SELECT pr_number, review_id FROM changes WHERE repository_id=%s AND review_id IS NOT NULL",
                             (API,)).fetchall())
    assert stored == {9001: diary_store.latest_review_id(db, IID, "acme/api", 9001),
                      9002: diary_store.latest_review_id(db, IID, "acme/api", 9002)} == {9001: "rv-a", 9002: "rv-b"}
    assert db.execute("SELECT count(*) FROM changes WHERE repository_id=%s", (API,)).fetchone()[0] == len(facts.shas["acme/api"]), \
        "the rewrite moved two numbers and added no row"
    rows, _ = read_rows(db, IID, scope_of(visible(API), ""), since=AGO, until=FUTURE)
    by_pr = {r.pr_number: r for r in rows if r.review_id}
    assert set(by_pr) == {9001, 9002}
    assert by_pr[9001].posted == 1, "only the finding the pull request showed"
    assert by_pr[9002].posted == 2
    assert all(r.posted is None for r in rows if r.review_id is None), "no review is no count, not zero"
    assert not diary_analysis.automatic(by_pr[9001]) and not diary_analysis.automatic(by_pr[9002])


def test_review_facts_count_only_scoped_reviews(db):                  # acme/api's critical finding is not web's
    _review(db, "rv-web", "acme/web", 9101)
    _review(db, "rv-api", "acme/api", 9102)
    _review(db, "rv-minor", "acme/web", 9103)
    _finding(db, "rv-web", "w1", at_merge="changed")
    _finding(db, "rv-api", "a1")                                       # blocking, shown, left unchanged: critical
    _finding(db, "rv-api", "a2", at_merge="changed")
    _finding(db, "rv-minor", "m1", severity=_MINOR)                    # judged and left unchanged, but not blocking
    _seed(db, reviews=[("acme/web", 9101), ("acme/web", 9103), ("acme/api", 9102)])
    cur = _cur()
    wide = review_facts(db, IID, scope_of(visible(WEB, API), ""), cur=cur, prev=None)
    assert [r.pr_number for r in wide.critical] == [9102] and (wide.addressed, wide.judged) == (2, 4)   # control
    narrow = review_facts(db, IID, scope_of(visible(WEB), ""), cur=cur, prev=None)
    assert narrow.critical == () and (narrow.addressed, narrow.judged) == (1, 2)
    chosen = review_facts(db, IID, scope_of(visible(WEB, API), "acme/web"), cur=cur, prev=None)
    assert chosen == narrow
    assert (wide.critical_findings, narrow.critical_findings) == (1, 0)


def test_critical_findings_count_findings_and_critical_changes_count_changes(db):
    """One change can carry more than one critical finding: the page says how many FINDINGS merged unfixed, and links the
    changes that carried them."""
    _review(db, "rv-two", "acme/web", 9160)
    _review(db, "rv-one", "acme/web", 9161)
    for fp in ("t1", "t2", "t3"):
        _finding(db, "rv-two", fp)                                     # three blocking, shown, left unchanged
    _finding(db, "rv-one", "o1")
    _finding(db, "rv-one", "o2", at_merge="changed")                   # fixed before the merge: not critical
    _seed(db, reviews=[("acme/web", 9160), ("acme/web", 9161)])
    got = review_facts(db, IID, scope_of(visible(WEB), ""), cur=_cur(), prev=None)
    assert sorted(r.review_id for r in got.critical) == ["rv-one", "rv-two"] and got.critical_findings == 4
    none = review_facts(db, IID, scope_of(visible(API), ""), cur=_cur(), prev=None)      # control: another repository's scope
    assert none.critical == () and none.critical_findings == 0


def test_one_review_on_two_changes_is_counted_once(db):
    _review(db, "rv-twice", "acme/web", 9150)
    _finding(db, "rv-twice", "t1", at_merge="changed")
    _seed(db, reviews=[("acme/web", 9150)])
    scope = scope_of(visible(WEB), "")
    once = review_facts(db, IID, scope, cur=_cur(), prev=None)
    second = db.execute("SELECT sha FROM changes WHERE repository_id=%s AND change_kind<>'auto' AND review_id IS NULL "
                        "ORDER BY occurred_at DESC LIMIT 1", (WEB,)).fetchone()[0]
    db.execute("UPDATE changes SET review_id='rv-twice' WHERE repository_id=%s AND sha=%s", (WEB, second))
    twice = review_facts(db, IID, scope, cur=_cur(), prev=None)
    assert len(twice.critical) == len(once.critical) and len(read_rows(db, IID, scope, since=AGO, until=FUTURE)[0]) > 2
    assert (once.addressed, once.judged) == (twice.addressed, twice.judged) == (1, 1)


def test_review_facts_leave_out_other_installations_automatic_changes_and_other_periods(db):
    _review(db, "rv-human", "acme/web", 9201)
    _review(db, "rv-bot", "acme/web", 9202)
    _review(db, "rv-old", "acme/web", 9203)
    for rid, fp in (("rv-human", "h1"), ("rv-bot", "b1"), ("rv-old", "o1")):
        _finding(db, rid, fp, at_merge="changed")
        _finding(db, rid, fp + "u", at_merge="unchanged")
    _seed(db, reviews=[("acme/web", 9201)])
    # the bot's change carries a review, and so does a change before the period
    bot = db.execute("SELECT sha FROM changes WHERE repository_id=%s AND change_kind='auto' ORDER BY occurred_at DESC",
                     (WEB,)).fetchone()[0]
    db.execute("UPDATE changes SET review_id='rv-bot', pr_number=9202 WHERE repository_id=%s AND sha=%s", (WEB, bot))
    old = db.execute("SELECT sha FROM changes WHERE repository_id=%s AND change_kind<>'auto' AND review_id IS NULL "
                     "ORDER BY occurred_at LIMIT 1", (WEB,)).fetchone()[0]
    db.execute("UPDATE changes SET review_id='rv-old', pr_number=9203 WHERE repository_id=%s AND sha=%s", (WEB, old))
    when = db.execute("SELECT occurred_at FROM changes WHERE sha=%s", (old,)).fetchone()[0]
    scope = scope_of(visible(WEB), "")
    short = diary_analysis.Period(NOW - timedelta(days=5), NOW + timedelta(days=1), 5)
    assert when < short.start, "FLOOR: the old change is outside the short period"
    got = review_facts(db, IID, scope, cur=short, prev=None)
    assert (got.addressed, got.judged) == (1, 2), "the bot's review and the old one are in neither number"
    assert [r.review_id for r in got.critical] == ["rv-human"]
    whole = review_facts(db, IID, scope, cur=_cur(90), prev=None)         # control: they are counted when they belong
    assert (whole.addressed, whole.judged) == (2, 4) and {r.review_id for r in whole.critical} == {"rv-human", "rv-old"}
    assert review_facts(db, IID + 1, scope, cur=short, prev=None).judged == 0, "another installation reads nothing"
    # a change that names another installation's review does not borrow that account's findings
    _review(db, "rv-foreign", "other/repo", 1, iid=OTHER)
    _finding(db, "rv-foreign", "f1", at_merge="changed")
    _finding(db, "rv-foreign", "f2")
    newest = db.execute("SELECT sha FROM changes WHERE repository_id=%s AND change_kind<>'auto' AND review_id IS NULL "
                        "ORDER BY occurred_at DESC LIMIT 1", (WEB,)).fetchone()[0]
    db.execute("UPDATE changes SET review_id='rv-foreign' WHERE repository_id=%s AND sha=%s", (WEB, newest))
    same = review_facts(db, IID, scope, cur=short, prev=None)
    assert (same.addressed, same.judged) == (1, 2) and [r.review_id for r in same.critical] == ["rv-human"]


def test_review_facts_previous_is_none_when_there_is_no_previous_period(db):
    _review(db, "rv-1", "acme/web", 9301)
    _review(db, "rv-2", "acme/web", 9302)
    _finding(db, "rv-1", "x1", at_merge="changed")
    _finding(db, "rv-2", "y1", at_merge="unchanged")
    _seed(db, reviews=[("acme/web", 9301), ("acme/web", 9302)])
    scope = scope_of(visible(WEB), "")
    reviewed = db.execute("SELECT review_id, occurred_at FROM changes WHERE review_id IN ('rv-1','rv-2') ORDER BY occurred_at").fetchall()
    assert [r[0] for r in reviewed] == ["rv-2", "rv-1"], "FLOOR: the seed reviews the newest change first"
    older, newer = reviewed[0][1], reviewed[1][1]
    cut = newer - timedelta(seconds=1)
    prev = diary_analysis.Period(cut - timedelta(days=60), cut, 60)
    cur = diary_analysis.Period(cut, NOW + timedelta(days=1), 30)
    assert older < cut <= newer
    none = review_facts(db, IID, scope, cur=cur, prev=None)
    assert none.judged_prev is None and none.addressed_prev is None and (none.addressed, none.judged) == (1, 1)
    some = review_facts(db, IID, scope, cur=cur, prev=prev)
    assert (some.judged_prev, some.addressed_prev) == (1, 0), "a measured period before is a number, even a small one"
    quiet = review_facts(db, IID, scope, cur=cur, prev=diary_analysis.Period(NOW - timedelta(days=3000), NOW - timedelta(days=2000), 1000))
    assert (quiet.judged_prev, quiet.addressed_prev) == (0, 0), "a period on record with no judged finding is 0, not None"


def test_review_facts_count_what_the_pull_request_showed_not_what_the_engine_published(db):
    # the removal's seed shape (test_changed_before_merge_counts_what_was_shown.py): a published row kept off the pull
    # request after the fact, whose line changed. The operator's pair counts it; the diary's never does.
    _review(db, "rv-shown", "acme/web", 9401)
    _review(db, "rv-kept", "acme/web", 9402)
    _finding(db, "rv-shown", "s1", at_merge="changed")
    _finding(db, "rv-kept", "k1", at_merge="changed", held_by=records.DECLINED)          # published, never shown
    _finding(db, "rv-kept", "k2", at_merge="unchanged", held_by=records.STOOD_DOWN)      # a critical one, also kept off
    _seed(db, reviews=[("acme/web", 9401)])
    scope = scope_of(visible(WEB), "")
    one = review_facts(db, IID, scope, cur=_cur(), prev=None)
    assert (one.addressed, one.judged) == (1, 1)                       # control: a shown 'changed' row moves both
    first = db.execute("SELECT sha FROM changes WHERE repository_id=%s AND review_id IS NULL AND change_kind<>'auto' "
                       "ORDER BY occurred_at DESC LIMIT 1", (WEB,)).fetchone()[0]
    db.execute("UPDATE changes SET review_id='rv-kept', pr_number=9402 WHERE repository_id=%s AND sha=%s", (WEB, first))
    two = review_facts(db, IID, scope, cur=_cur(), prev=None)
    assert (two.addressed, two.judged) == (1, 1), "the kept-off findings moved nothing"
    assert two.critical == (), "and a kept-off critical finding is not critical"
    totals = metrics.totals(db, installation_id=IID, days=30)
    assert (totals["addressed"], totals["judged"]) == (2, 3), "FLOOR: the operator's pair does count them"
    assert posted.changed_before_merge(db, installation_id=IID, days=30) == (two.addressed, two.judged), \
        "and the diary's pair is the customer card's"


# --- coverage ----------------------------------------------------------------------------------------------------


def test_coverage_waits_for_every_backfill_and_a_cut_one_starts_at_its_oldest_row(db):
    _seed(db)
    scope = scope_of(visible(WEB, API), "")
    done = coverage(db, IID, scope)
    assert done.since == AGO and not done.running and done.recorded == 0 and not done.cut and done.failed == ()
    db.execute("UPDATE diary_backfills SET since = %s WHERE repository_id = %s", (AGO + timedelta(days=5), API))
    assert coverage(db, IID, scope).since == AGO + timedelta(days=5), "the latest since: every repository is held from there"
    oldest = db.execute("SELECT min(occurred_at) FROM changes WHERE repository_id=%s", (WEB,)).fetchone()[0]
    assert oldest > AGO + timedelta(days=5), "FLOOR: web's oldest row is later than any backfill since"
    db.execute("UPDATE diary_backfills SET cut = true WHERE repository_id = %s", (WEB,))
    cut = coverage(db, IID, scope)
    assert cut.since == oldest and cut.cut is True, "a cut backfill counts from its oldest row"
    db.execute("UPDATE diary_backfills SET state = 'running', recorded = 37 WHERE repository_id = %s", (API,))
    running = coverage(db, IID, scope)
    assert running.since is None and running.running is True and running.recorded == 37
    web_only = coverage(db, IID, scope_of(visible(WEB), ""))
    assert web_only.since == oldest, "a running backfill outside the scope is not waited for"
    assert web_only.running is False and web_only.recorded == 0, "nor does it show as work in this scope"
    db.execute("UPDATE diary_backfills SET state = 'failed', recorded = 0 WHERE repository_id = %s", (API,))
    failed = coverage(db, IID, scope)
    assert failed.since is None and not failed.running and failed.failed == (Repo(API, "acme/api", "main"),)
    assert coverage(db, IID, scope_of(visible(WEB), "")).failed == (), "a failure outside the scope is not this scope's"
    for state in ("queued", "stopped"):
        db.execute("UPDATE diary_backfills SET state = %s WHERE repository_id = %s", (state, API))
        assert coverage(db, IID, scope).since is None
    db.execute("UPDATE diary_backfills SET state = 'queued' WHERE repository_id = %s", (API,))
    assert coverage(db, IID, scope).running is True
    db.execute("DELETE FROM changes WHERE repository_id = %s", (WEB,))
    assert coverage(db, IID, scope_of(visible(WEB), "")).since is None, "a cut backfill with no row says nothing"


def test_a_cut_backfill_is_named_for_its_repository_inside_the_scope_only(db):
    _seed(db)
    both = scope_of(visible(WEB, API), "")
    assert diary_views.cut_backfills(db, IID, both) == ()
    db.execute("UPDATE diary_backfills SET cut = true WHERE repository_id = %s", (WEB,))
    assert diary_views.cut_backfills(db, IID, both) == (Repo(WEB, "acme/web", "main"),)
    assert diary_views.cut_backfills(db, IID, scope_of(visible(API), "")) == (), "a cut elsewhere is not this scope's"
    assert diary_views.cut_backfills(db, IID, scope_of(visible(), "")) == ()
    assert diary_views.cut_backfills(db, IID + 1, both) == (), "another installation's backfills are not read"


def test_a_repository_without_a_backfill_row_keeps_coverage_open(db):
    _seed(db, repos=[(WEB, "acme/web")])
    web_only = scope_of(visible(WEB), "")
    assert coverage(db, IID, web_only).since == AGO and missing_backfills(db, IID, web_only) == ()       # control
    both = scope_of(visible(WEB, API), "")
    assert coverage(db, IID, both).since is None, "api was never asked for: no row is not done"
    assert missing_backfills(db, IID, both) == (Repo(API, "acme/api", "main"),)
    assert missing_backfills(db, IID, scope_of(visible(WEB, API), "acme/web")) == ()
    assert missing_backfills(db, IID + 1, web_only) == (Repo(WEB, "acme/web", "main"),), "a backfill of another installation is not this one's"


# --- the shared cache ---------------------------------------------------------------------------------------------


def test_a_visible_read_leaves_its_answer_in_the_process_wide_cache():
    from diffox.service import diary_access

    got = diary_access.visible_repositories("tok-leaves-it", IID, read=lambda t, i: ([{"id": 1, "full_name": "o/r"}], False))
    assert got is not None and diary_access._CACHE, "FLOOR: a read does fill the cache this package's fixture empties"


def test_the_next_test_starts_with_an_empty_visible_cache():
    from diffox.service import diary_access

    assert not diary_access._CACHE
