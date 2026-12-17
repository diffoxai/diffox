"""`GET …/diary/shipped` (`api_diary.shipped`): one repository's changes of the period by the release that carried each out,
end to end against the real schema and a fake GitHub, in `test_the_api_diary.py`'s world: `diary_seed`'s real merged pull
requests and releases in `acme/web` and `acme/api`, both read ninety days back; `reviewed` adds to `acme/api` one change
half an hour old, after its newest release.

The claim is one rule, `diary_views.release_of`'s: a change is carried by the first release at or after its time. So the
groups are compared with what that function answers for each change, read from the database.
"""
from __future__ import annotations

import collections
import datetime as dt

import pytest

from diffox.service import api_diary, diary_access, diary_analysis, diary_store, diary_views, github
from tests.service import proto_seed
from tests.service.api_console import NOW, refused
from tests.service.test_the_api_diary import HIDDEN_TITLE, SEEDED, _change, _get, _visible, reviewed, world  # noqa: F401 - fixtures

pytestmark = pytest.mark.usefixtures("_database_gate")


def _shipped(the, iid: int = 21, **query) -> dict:
    answer = _get(the, f"{iid}/diary/shipped", **query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _by_rule(db, iid: int, repo: str, days: int) -> tuple:
    """`({release sha: [change sha, …]}, [waiting sha, …])` of the period by `diary_views.release_of`, one change at a time."""
    scope = diary_views.scope_of(_visible(repo), repo)
    cur = diary_analysis.periods(NOW, days, 0)[0]
    rows, cut = diary_views.read_rows(db, iid, scope, since=cur.start, until=cur.end)
    assert not cut
    carried, waiting = collections.defaultdict(list), []
    for row in rows:
        release = diary_views.release_of(db, iid, row)
        (waiting if release is None else carried[release.sha]).append(row.sha)
    return carried, waiting


def _release(db, repo: str, *, ago: dt.timedelta, tag: str, sha: str, iid: int = 21) -> None:
    diary_store.write_release(db, installation_id=iid, repository_id=proto_seed.repo_id(repo), sha=sha * 40,
                              released_at=NOW - ago, tag=tag)


def test_every_change_of_the_period_is_under_the_release_that_carried_it_or_waits(reviewed, db):  # noqa: F811
    for repo in SEEDED:
        for days in (7, 30, 90):
            body = _shipped(reviewed, days=str(days), repository=repo)
            carried, waiting = _by_rule(db, 21, repo, days)
            items = body["releases"]["items"]
            assert body["releases"]["total"] == len(items) > 1, (repo, days)
            assert [one["at"] for one in items] == sorted((one["at"] for one in items), reverse=True), "newest first"
            assert {one["sha"]: one["records"] for one in items} == {
                one["sha"]: len(carried.get(one["sha"], ())) for one in items}, (repo, days)
            assert sum(len(shas) for shas in carried.values()) == sum(one["records"] for one in items), "no change under a release not listed"
            assert body["waiting"]["records"] == len(waiting), (repo, days)
            whole = _get(reviewed, "21/diary/summary", days=str(days), repository=repo).json()
            assert sum(one["records"] for one in items) + body["waiting"]["records"] == whole["deeper"]["records"], (repo, days)
            assert sum(one["changes"] for one in items) + body["waiting"]["changes"] == whole["status"]["changes"], (repo, days)
            assert len(items) == whole["status"]["releases"], (repo, days)
    api = _shipped(reviewed, days="30", repository="acme/api")
    assert api["waiting"]["records"] == 1 and api["waiting"]["newest"][0]["sha"] == reviewed.reviewed, \
        "the change half an hour old is after every release"
    assert _shipped(reviewed, days="30", repository="acme/web")["waiting"]["records"] == 0, "control: nothing waits there"
    assert max(one["records"] for one in api["releases"]["items"]) > 1 and min(one["records"] for one in api["releases"]["items"]) >= 0


def test_what_a_release_carried_counts_every_change_and_names_the_newest_people_made(world, db):  # noqa: F811
    body = _shipped(world, days="30", repository="acme/web")
    scope = diary_views.scope_of(_visible("acme/web"), "acme/web")
    cur = diary_analysis.periods(NOW, 30, 0)[0]
    rows, _cut = diary_views.read_rows(db, 21, scope, since=cur.start, until=cur.end)
    seen = {"automatic": 0, "named_fewer": 0, "fixes": 0}
    for one in body["releases"]["items"]:
        mine = [r for r in rows if (rel := diary_views.release_of(db, 21, r)) is not None and rel.sha == one["sha"]]
        human = [r for r in mine if not diary_analysis.automatic(r)]
        assert (one["records"], one["changes"]) == (len(mine), len(human)), one["tag"]
        assert one["fixes"] == sum(1 for r in human if r.change_kind == "fix"), one["tag"]
        assert [c["sha"] for c in one["newest"]] == [r.sha for r in human[:api_diary.SHIPPED_NAMED]], "the newest people made, newest first"
        assert all(c["kind"] != "auto" and c["headline"] for c in one["newest"]), one["tag"]
        seen["automatic"] += len(mine) - len(human)
        seen["named_fewer"] += len(human) > api_diary.SHIPPED_NAMED
        seen["fixes"] += one["fixes"]
    assert all(seen.values()), f"control: the seed holds automatic changes, a release with more than it names, and fixes: {seen}"


def test_a_release_at_the_very_moment_of_a_change_carries_it_and_of_two_at_one_moment_the_first(world, db):  # noqa: F811
    world.github.repository(21, proto_seed.repo_id("acme/docs"), "acme/docs")
    diary_access._CACHE.clear()
    for n, hours in ((0xD1, 30), (0xD2, 20), (0xD3, 10)):
        _change(db, 21, "acme/docs", title=f"change {n:x}", ago=dt.timedelta(hours=hours), n=n)
    _release(db, "acme/docs", ago=dt.timedelta(hours=20), tag="v1", sha="a")      # at the second change's own moment
    _release(db, "acme/docs", ago=dt.timedelta(hours=5), tag="v2", sha="b")
    _release(db, "acme/docs", ago=dt.timedelta(hours=5), tag="v2-again", sha="c")  # the same moment, written after
    body = _shipped(world, days="7", repository="acme/docs")
    said = {one["tag"]: [c["sha"] for c in one["newest"]] for one in body["releases"]["items"]}
    assert said == {"v2-again": [], "v2": [f"{0xD3:040x}"], "v1": [f"{0xD2:040x}", f"{0xD1:040x}"]}, \
        "at or after: the release at a change's own moment carries it; of two at one moment the one written first does"
    carried, waiting = _by_rule(db, 21, "acme/docs", 7)
    assert {sha: len(shas) for sha, shas in carried.items()} == {"a" * 40: 2, "b" * 40: 1} and waiting == [], "control: the rule itself"
    assert [one["tag"] for one in body["releases"]["items"]] == ["v2-again", "v2", "v1"], "newest first, the later written first"
    assert body["waiting"] == {"records": 0, "changes": 0, "fixes": 0, "newest": []}


def test_a_count_is_whole_only_where_the_diary_holds_the_whole_stretch_back_to_the_release_before(world, db):  # noqa: F811
    read = _shipped(world, days="30", repository="acme/web")["releases"]["items"]
    assert [one["whole"] for one in read] == [True] * (len(read) - 1) + [False], \
        "read ninety days back: every release but the period's oldest, whose stretch reaches out of the period"
    # NEVER READ: the diary holds this repository from the first change it saw of it, eighteen hours ago.
    world.github.repository(21, proto_seed.repo_id("acme/docs"), "acme/docs")
    diary_access._CACHE.clear()
    _release(db, "acme/docs", ago=dt.timedelta(hours=40), tag="v1", sha="a")
    _release(db, "acme/docs", ago=dt.timedelta(hours=20), tag="v2", sha="b")
    _change(db, 21, "acme/docs", title="the first it saw", ago=dt.timedelta(hours=18), n=0xD1)
    _release(db, "acme/docs", ago=dt.timedelta(hours=10), tag="v3", sha="c")
    _change(db, 21, "acme/docs", title="later", ago=dt.timedelta(hours=8), n=0xD2)
    _release(db, "acme/docs", ago=dt.timedelta(hours=4), tag="v4", sha="d")
    unread = {one["tag"]: (one["records"], one["whole"]) for one in _shipped(world, days="7", repository="acme/docs")["releases"]["items"]}
    assert unread == {"v4": (1, True), "v3": (1, False), "v2": (0, False), "v1": (0, False)}, \
        "v3's stretch begins at v2, before the first change the diary holds: its one change may not be all it carried"


def test_a_read_that_stopped_at_its_bound_counts_whole_only_past_where_it_stopped(world, db, monkeypatch):  # noqa: F811
    whole = _shipped(world, days="30", repository="acme/web")
    assert whole["rows"]["cut"] is False and sum(one["whole"] for one in whole["releases"]["items"]) > 3
    newest = whole["releases"]["items"]
    kept = newest[0]["records"] + newest[1]["records"] + 1    # into the third newest release's stretch, and no further
    assert newest[2]["records"] > 1, "control: that stretch holds more than the one row kept of it"
    monkeypatch.setattr(diary_views, "READ_MOST", kept)
    cut = _shipped(world, days="30", repository="acme/web")
    assert cut["rows"] == {"read": kept, "most": kept, "cut": True}
    said = [(one["tag"], one["records"], one["whole"]) for one in cut["releases"]["items"]]
    assert said[:3] == [(newest[0]["tag"], newest[0]["records"], True), (newest[1]["tag"], newest[1]["records"], True),
                        (newest[2]["tag"], 1, False)], "the stretch the read stopped inside is not whole, and says what was loaded"
    assert all(whole_ is False and records == 0 for _tag, records, whole_ in said[3:]) and len(said) == len(newest)


def test_the_newest_releases_are_listed_and_the_answer_says_how_many_there_are(world, monkeypatch):  # noqa: F811
    every = _shipped(world, days="30", repository="acme/web")["releases"]
    assert every["total"] == len(every["items"]) > 3
    monkeypatch.setattr(api_diary, "RELEASES_MOST", 3)
    few = _shipped(world, days="30", repository="acme/web")["releases"]
    assert few == {"items": every["items"][:3], "total": every["total"]}


def test_it_is_asked_of_one_repository_the_reader_sees(world):  # noqa: F811
    refused(_get(world, "21/diary/shipped", days="30"), 400, "validation_failed")
    assert _get(world, "21/diary/shipped", days="30").json()["fields"] == [{"name": "repository", "code": "missing"}]
    refused(_get(world, "21/diary/shipped", repository=" "), 400, "validation_failed")
    refused(_get(world, "21/diary/shipped", repository="acme/nope"), 400, "validation_failed")
    refused(_get(world, "21/diary/shipped", repository="acme/infra"), 400, "validation_failed")
    refused(_get(world, "21/diary/shipped", repository="acme/api", days="14"), 400, "invalid_window")
    refused(_get(world, "23/diary/shipped", repository="acme/api"), 404, "not_found")
    refused(world.get("/api/v1/installations/21/diary/shipped"), 401, "unauthenticated")
    body = _shipped(world, repository="acme/api")
    assert body["repository"] == {"repository_id": proto_seed.repo_id("acme/api"), "full_name": "acme/api"} and body["window"]["days"] == 30
    world.github.reachable[21].append(world.github.app_repositories[21][2])
    diary_access._CACHE.clear()
    shown = _shipped(world, repository="acme/infra", days="7")
    assert shown["waiting"]["records"] == 1 and shown["waiting"]["newest"][0]["headline"] == HIDDEN_TITLE and shown["releases"] == {
        "items": [], "total": 0}, "control: once GitHub shows it, the same repository is read"


def test_a_list_github_did_not_give_is_said_and_nothing_is_listed(world):  # noqa: F811
    world.github.listing_refusal = github.GitHubError("GitHub is down", status=502)
    diary_access._CACHE.clear()
    body = _get(world, "21/diary/shipped", repository="acme/api").json()
    assert body["state"] == "unreadable" and body["releases"] is None and body["waiting"] is None and body["window"] is None
    world.github.listing_refusal = None
    diary_access._CACHE.clear()
    assert _shipped(world, repository="acme/api")["releases"]["items"], "control"
